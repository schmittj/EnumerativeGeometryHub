#!/usr/bin/env python3
"""Run an agent CLI (claude or codex) in a sandbox under the normal user account.

    ops/agent_sandbox.py JOB_DIR -- claude -p ...          # normal run
    ops/agent_sandbox.py --login LOGIN_DIR -- claude       # interactive login (keeps the terminal)

Layers (see ops/SETUP-ada.md for the threat model):
  network   own network namespace via pasta (no gateway or host-loopback mapping, no port
            forwarding); nftables in that namespace drop private, special and ETH destinations
            except the DNS servers
  files     bubblewrap: read-only /usr, minimal /etc with a generated resolv.conf, private /tmp
            /run /proc /dev; JOB_DIR read-only except JOB_DIR/out; a fresh home per run, copied
            from the template of this engine only (EG_AGENT_TEMPLATE/<engine>)
  process   new user/PID/IPC/UTS namespaces, --new-session, no capabilities, no nested user
            namespaces, seccomp filter (ops/seccomp_filter.py), allowlisted environment (secrets
            only in the environment, never on a command line), file-size limit, cgroup limits
            when a user systemd instance is available (required when EG_REQUIRE_CGROUP=1)
After the run, only the engine's login token file is copied back into the template, read through
O_NOFOLLOW descriptors (no symlinked directories), size-capped, with the same JSON key structure
as before, written atomically. One run per engine at a time (lock on the template).

Environment: EG_AGENT_TEMPLATE (dir with claude/ and codex/ subdirs), EG_AGENT_TOOLS (read-only:
bin/claude, node/ with codex), EG_AGENT_KEYS (optional, mode 600: ANTHROPIC_API_KEY=, OPENAI_API_KEY=),
EG_JOBS_ROOT (job dirs must be below it), EG_SANDBOX_DEV_SHARED_NET=1 (no pasta: development only).
"""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOKEN_FILES = {"claude": ".claude/.credentials.json", "codex": ".codex/auth.json"}
KEY_VARS = {"claude": "ANTHROPIC_API_KEY", "codex": "OPENAI_API_KEY"}
ETC_FILES = ["/etc/pki/tls/certs/ca-bundle.crt", "/etc/pki/ca-trust/extracted", "/etc/ssl/certs",
             "/etc/ca-certificates", "/etc/crypto-policies", "/etc/alternatives", "/etc/nsswitch.conf",
             "/etc/hosts", "/etc/localtime", "/etc/host.conf", "/etc/ld.so.cache", "/etc/ld.so.conf"]
BLOCK4 = ["0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12",
          "192.0.0.0/24", "192.168.0.0/16", "198.18.0.0/15", "224.0.0.0/4", "240.0.0.0/4",
          "129.132.0.0/16", "82.130.64.0/18", "192.33.87.0/24", "192.33.88.0/21", "192.33.96.0/20",
          "195.176.96.0/19"]   # last six: ETH
BLOCK6 = ["::/128", "::1/128", "::ffff:0:0/96", "64:ff9b::/96", "2002::/16", "2001::/32", "fc00::/7", "fe80::/10",
          "ff00::/8", "2001:67c:10ec::/48"]   # mapped/translated/tunnelled IPv4; last: ETH


def die(msg: str) -> None:
    print(f"agent_sandbox: {msg}", file=sys.stderr)
    sys.exit(2)


def nameservers() -> tuple[list[str], list[str]]:
    src = "/run/systemd/resolve/resolv.conf" if os.access("/run/systemd/resolve/resolv.conf", os.R_OK) \
        else os.path.realpath("/etc/resolv.conf")
    v4, v6 = [], []
    for line in Path(src).read_text().splitlines():
        p = line.split()
        if len(p) >= 2 and p[0] == "nameserver" and not p[1].startswith(("127.", "::1")):
            (v6 if ":" in p[1] else v4).append(p[1])
    if not v4 + v6:
        die("no upstream nameserver found")
    return v4, v6


def nft_rules(dns4: list[str], dns6: list[str]) -> str:
    acc = []
    if dns4:
        acc.append(f"ip daddr {{ {', '.join(dns4)} }} meta l4proto {{ tcp, udp }} th dport 53 accept")
    if dns6:
        acc.append(f"ip6 daddr {{ {', '.join(dns6)} }} meta l4proto {{ tcp, udp }} th dport 53 accept")
    return ("table inet egsandbox {\n  chain out {\n    type filter hook output priority 0; policy accept;\n"
            "    oifname \"lo\" accept\n" + "".join(f"    {a}\n" for a in acc) +
            f"    ip daddr {{ {', '.join(BLOCK4)} }} drop\n    ip6 daddr {{ {', '.join(BLOCK6)} }} drop\n  }}\n}}\n")


# ------------------------------------------------------------------ safe token copy-back

def _open_beneath(root: str, rel: str) -> int:
    """Open root/rel for reading without following any symlink on the way (O_NOFOLLOW per component)."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parts = rel.split("/")
        for p in parts[:-1]:
            nfd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nfd
        return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    finally:
        os.close(fd)


def _read_capped(root: str, rel: str, cap: int = 65536) -> bytes | None:
    try:
        fd = _open_beneath(root, rel)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > cap:
            return None
        data = os.read(fd, cap + 1)
        return data if len(data) <= cap else None
    finally:
        os.close(fd)


def _shape(x, depth=0):
    """Key structure of a JSON value (values ignored), for comparing token files."""
    if isinstance(x, dict) and depth < 3:
        return {k: _shape(v, depth + 1) for k, v in sorted(x.items())}
    return type(x).__name__


def _write_atomic(template: str, rel: str, data: bytes) -> None:
    d = os.path.join(template, os.path.dirname(rel))
    os.makedirs(d, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tok.")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, os.path.join(template, rel))


def copy_back_token(engine: str, runhome: str, template: str, login: bool = False) -> None:
    """Normal runs: accept a refreshed token only with the same key structure as before.
    Login runs (operator present): accept a new token file, and Claude's onboarding state."""
    rel = TOKEN_FILES[engine]
    new = _read_capped(runhome, rel)
    old = _read_capped(template, rel)
    if new is None or new == old:
        return
    try:
        nj = json.loads(new)
        oj = json.loads(old) if old is not None else None
    except ValueError:
        return
    if not isinstance(nj, dict):
        return
    if oj is None and not login:
        return
    if oj is not None and _shape(nj) != _shape(oj) and not login:
        print("agent_sandbox: token file changed structure, not copied back", file=sys.stderr)
        return
    _write_atomic(template, rel, new)
    if login and engine == "claude":
        state = _read_capped(runhome, ".claude.json", cap=1_000_000)
        if state is not None:
            _write_atomic(template, ".claude.json", state)


# ------------------------------------------------------------------ main

def main() -> None:
    args = sys.argv[1:]
    login = args[:1] == ["--login"]
    if login:
        args = args[1:]
    if len(args) < 3 or args[1] != "--":
        die("usage: agent_sandbox.py [--login] JOB_DIR -- COMMAND ...")
    job, cmd = os.path.realpath(args[0]), args[2:]
    engine = os.path.basename(cmd[0])
    if engine not in TOKEN_FILES:
        if engine not in ("bash", "sh") or not os.environ.get("EG_SANDBOX_ALLOW_SHELL"):
            die(f"unknown engine {engine!r}")
    home = os.path.expanduser("~")
    tbase = os.path.realpath(os.environ.get("EG_AGENT_TEMPLATE", f"{home}/.local/share/eg-hub/agent-template"))
    template = os.path.join(tbase, engine if engine in TOKEN_FILES else "shell")
    tools = os.path.realpath(os.environ.get("EG_AGENT_TOOLS", f"{home}/.local/share/eg-hub/tools"))
    jobs_root = os.path.realpath(os.environ.get("EG_JOBS_ROOT", os.path.dirname(job)))
    if not job.startswith(jobs_root + os.sep):
        die(f"job dir must be below {jobs_root}")
    out = os.path.join(job, "out")
    if not os.path.isdir(out) or os.path.islink(out):
        die(f"missing {out}")
    if not os.path.isdir(template) or not os.path.isdir(tools):
        die(f"missing template {template} or tools {tools}")
    os.umask(0o077)

    import signal

    def _term(*_):
        raise SystemExit(143)     # unwind: subprocess.run kills the child, finally cleans up
    signal.signal(signal.SIGTERM, _term)
    lock = open(os.path.join(template, ".lock"), "w")   # one run per engine at a time
    fcntl.flock(lock, fcntl.LOCK_EX)
    tmp = tempfile.mkdtemp(prefix="eg-sbx.")
    status = 1
    try:
        runhome = os.path.join(tmp, "home")
        shutil.copytree(template, runhome, symlinks=True, ignore=shutil.ignore_patterns(".lock", ".tok.*"))
        dns4, dns6 = nameservers()
        resolv = os.path.join(tmp, "resolv.conf")
        Path(resolv).write_text("".join(f"nameserver {a}\n" for a in dns4 + dns6))
        seccomp = os.path.join(tmp, "seccomp.bpf")
        subprocess.run([sys.executable, str(HERE / "seccomp_filter.py"), seccomp], check=True)

        bw = ["bwrap", "--unshare-user", "--unshare-ipc", "--unshare-pid", "--unshare-uts", "--unshare-cgroup-try",
              "--disable-userns", "--cap-drop", "ALL", "--die-with-parent",
              "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/sbin", "/sbin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--tmpfs", "/etc"]
        for f in ETC_FILES:
            if os.path.exists(f):
                bw += ["--ro-bind", f, f]
        bw += ["--ro-bind", resolv, "/etc/resolv.conf", "--proc", "/proc", "--dev", "/dev",
               "--tmpfs", "/tmp", "--tmpfs", "/run", "--bind", runhome, "/home/agent",
               "--ro-bind", tools, "/opt/eg-tools", "--ro-bind", job, job, "--bind", out, out,
               "--chdir", job, "--hostname", "eg-agent-sandbox", "--seccomp", "9"]
        if not login:
            bw.append("--new-session")
        bw += ["--"] + cmd

        env = {"HOME": "/home/agent", "USER": "agent", "LOGNAME": "agent", "LANG": "C.UTF-8", "TMPDIR": "/tmp",
               "PATH": "/opt/eg-tools/bin:/opt/eg-tools/node/bin:/usr/bin", "CODEX_HOME": "/home/agent/.codex",
               "DISABLE_AUTOUPDATER": "1"}
        if login and os.environ.get("TERM"):
            env["TERM"] = os.environ["TERM"]
        keys = os.environ.get("EG_AGENT_KEYS")
        if keys and engine in KEY_VARS:
            for line in Path(keys).read_text().splitlines():
                k, _, v = line.partition("=")
                if k.strip() == KEY_VARS[engine] and v.strip():
                    env[k.strip()] = v.strip()   # environment only: not visible to other users

        if shutil.which("pasta"):
            dns = (dns4 + dns6)[0]
            nft = shutil.which("nft") or shutil.which("nft", path="/usr/sbin:/sbin")
            if not nft:
                die("nft not found: cannot restrict egress")
            helptext = subprocess.run(["pasta", "--help"], capture_output=True, text=True).stdout
            hostlo = ["--map-host-loopback", "none"] if "--map-host-loopback" in helptext else []
            chain = ["pasta", "--config-net", "-q", "--no-map-gw", *hostlo,
                     "-t", "none", "-u", "none", "-T", "none", "-U", "none", "--dns", dns, "--",
                     "/usr/bin/sh", "-c", 'printf "%s" "$0" | ' + nft + ' -f - && f=$1 && shift && exec "$@" 9<"$f"',
                     nft_rules(dns4, dns6), seccomp] + bw
        elif os.environ.get("EG_SANDBOX_DEV_SHARED_NET") == "1":
            print("agent_sandbox: WARNING pasta missing, host network shared (development only)", file=sys.stderr)
            chain = ["/usr/bin/sh", "-c", 'f=$0 && exec "$@" 9<"$f"', seccomp] + bw
        else:
            die("pasta not found: refusing to run without network isolation")
        chain = ["prlimit", "--fsize=2147483648", "--"] + chain
        systemd_env = {k: os.environ[k] for k in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS") if k in os.environ}
        have_cgroup = shutil.which("systemd-run") and subprocess.run(
            ["systemctl", "--user", "show-environment"], env={**systemd_env, "PATH": "/usr/bin"},
            capture_output=True).returncode == 0
        if have_cgroup:
            chain = ["systemd-run", "--user", "--scope", "--quiet", "--description=eg-agent-sandbox",
                     "--expand-environment=no", "-p", "MemoryMax=8G", "-p", "TasksMax=512",
                     "-p", "CPUQuota=400%", "-p", "RuntimeMaxSec=5400"] + chain
            env.update(systemd_env)
        elif os.environ.get("EG_REQUIRE_CGROUP") == "1":
            die("no user systemd instance: cgroup limits unavailable (enable lingering)")
        status = subprocess.run(chain, env=env).returncode
        if status == 0 and engine in TOKEN_FILES:
            copy_back_token(engine, runhome, template, login)
    finally:
        for dirpath, dirnames, _ in os.walk(tmp, followlinks=False):
            for d in dirnames:
                p = os.path.join(dirpath, d)
                if not os.path.islink(p):
                    os.chmod(p, 0o700)
        shutil.rmtree(tmp, ignore_errors=True)
        lock.close()
    sys.exit(status)


if __name__ == "__main__":
    main()
