#!/usr/bin/env bash
# Run an agent CLI (claude / codex) inside a sandbox, under the normal user account.
#
#   ops/agent-sandbox.sh JOB_DIR -- claude -p ...
#
# Layers:
#   network   own network namespace via pasta: internet yes; host loopback, the host's abstract Unix
#             sockets and other users' local services no; private/link-local ranges and the ETH
#             network blocked by nftables inside the namespace (except the DNS servers)
#   files     bubblewrap: read-only /usr, a minimal /etc (TLS, NSS, a generated resolv.conf),
#             private /tmp /run /proc /dev; JOB_DIR read-only except JOB_DIR/out; a fresh home per run
#             seeded from the agent template (only the agent CLIs' own logins and settings). Not
#             visible: the user's home (ssh keys, git credentials, other projects), /userdata, /mnt,
#             the repository checkout, its deploy key.
#   process   new PID/IPC/UTS namespaces, --new-session (no TIOCSTI), all capabilities dropped,
#             no further user namespaces, seccomp filter (ops/seccomp_filter.py: no keyctl, bpf,
#             ptrace, userfaultfd, io_uring, mount, ...), cleared environment, file-size limit, cgroup limits when
#             a user systemd instance is available
# After the run only refreshed login tokens are copied back to the template (after a format check);
# everything else the agent wrote to its home is discarded.
#
# Environment: EG_AGENT_TEMPLATE (dir with .claude/.credentials.json, .claude.json, .codex/auth.json,
# .codex/config.toml), EG_AGENT_TOOLS (read-only: bin/claude, node/ with codex), optional
# EG_AGENT_KEYS (file with ANTHROPIC_API_KEY=... / OPENAI_API_KEY=... lines, mode 600),
# EG_JOBS_ROOT (job dirs must be below it). EG_SANDBOX_DEV_SHARED_NET=1 allows running without
# pasta (local development only; the host network is then shared).
set -euo pipefail
umask 077

JOB=$(realpath "$1"); shift
[ "${1:-}" = "--" ] && shift
TEMPLATE=$(realpath "${EG_AGENT_TEMPLATE:-$HOME/.local/share/eg-hub/agent-template}")
TOOLS=$(realpath "${EG_AGENT_TOOLS:-$HOME/.local/share/eg-hub/tools}")
JOBS_ROOT=$(realpath "${EG_JOBS_ROOT:-$(dirname "$JOB")}")

case "$JOB" in "$JOBS_ROOT"/?*) ;; *) echo "job dir must be below $JOBS_ROOT" >&2; exit 2;; esac
[ -d "$JOB/out" ] && [ ! -L "$JOB/out" ] || { echo "missing $JOB/out" >&2; exit 2; }
[ -d "$TEMPLATE" ] && [ -d "$TOOLS" ] || { echo "missing agent template or tools dir" >&2; exit 2; }

RUNHOME=$(mktemp -d "${TMPDIR:-/tmp}/eg-agent-home.XXXXXX")
RESOLV=$(mktemp "${TMPDIR:-/tmp}/eg-resolv.XXXXXX")
SECCOMP=$(mktemp "${TMPDIR:-/tmp}/eg-seccomp.XXXXXX")
trap 'rm -rf "$RUNHOME" "$RESOLV" "$SECCOMP"' EXIT
python3 "$(dirname "$(realpath "$0")")/seccomp_filter.py" "$SECCOMP"
cp -a "$TEMPLATE/." "$RUNHOME/"

# upstream DNS servers (systemd-resolved's stub on 127.0.0.53 is not reachable from the namespace)
SRC=$(realpath /etc/resolv.conf); [ -r /run/systemd/resolve/resolv.conf ] && SRC=/run/systemd/resolve/resolv.conf
grep -E '^nameserver' "$SRC" | grep -vE ' (127\.|::1)' > "$RESOLV" || true
[ -s "$RESOLV" ] || { echo "no upstream nameserver found" >&2; exit 2; }
DNS4=$(awk '$2 ~ /\./ {print $2}' "$RESOLV" | paste -sd, -)

# minimal /etc
ETC=()
for f in /etc/pki /etc/ssl /etc/ca-certificates /etc/crypto-policies /etc/alternatives /etc/nsswitch.conf \
         /etc/hosts /etc/passwd /etc/group /etc/localtime /etc/host.conf /etc/ld.so.cache /etc/ld.so.conf; do
  [ -e "$f" ] && ETC+=(--ro-bind "$f" "$f")
done

BWRAP=(bwrap
  --unshare-user --unshare-ipc --unshare-pid --unshare-uts --unshare-cgroup-try
  --disable-userns --cap-drop ALL --die-with-parent --new-session
  --ro-bind /usr /usr
  --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64
  --tmpfs /etc "${ETC[@]}" --ro-bind "$RESOLV" /etc/resolv.conf
  --proc /proc --dev /dev --tmpfs /tmp --tmpfs /run
  --bind "$RUNHOME" /home/agent
  --ro-bind "$TOOLS" /opt/eg-tools
  --ro-bind "$JOB" "$JOB" --bind "$JOB/out" "$JOB/out" --chdir "$JOB"
  --hostname eg-agent-sandbox
  --seccomp 9
)

# environment: cleared; secrets go through the environment (never argv, which all users see via ps)
ENV=(HOME=/home/agent USER=agent LOGNAME=agent LANG=C.UTF-8 TMPDIR=/tmp
     PATH=/opt/eg-tools/bin:/opt/eg-tools/node/bin:/usr/bin:/usr/sbin CODEX_HOME=/home/agent/.codex
     DISABLE_AUTOUPDATER=1)
if [ -n "${EG_AGENT_KEYS:-}" ]; then
  while IFS='=' read -r k v; do
    case "$k" in ANTHROPIC_API_KEY|OPENAI_API_KEY) ENV+=("$k=$v");; esac
  done < "$EG_AGENT_KEYS"
fi

# nftables inside the new network namespace: no private, link-local or ETH destinations except DNS
NFT="table inet egsandbox {
  chain out {
    type filter hook output priority 0; policy accept;
    oifname \"lo\" accept
    ip daddr { ${DNS4:-127.0.0.2} } udp dport 53 accept
    ip daddr { ${DNS4:-127.0.0.2} } tcp dport 53 accept
    ip daddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10, 169.254.0.0/16, 127.0.0.0/8, 129.132.0.0/16, 82.130.64.0/18, 192.33.87.0/24, 195.176.96.0/19 } drop
    ip6 daddr { fc00::/7, fe80::/10, 2001:67c:10ec::/48, ::1/128 } drop
  }
}"

limits=()
if command -v systemd-run >/dev/null && systemctl --user show-environment >/dev/null 2>&1; then
  limits=(systemd-run --user --scope --quiet -p MemoryMax=8G -p TasksMax=512 -p CPUQuota=400%)
fi

status=0
if command -v pasta >/dev/null; then
  "${limits[@]}" env -i "${ENV[@]}" prlimit --fsize=2147483648 -- \
    pasta --config-net -q --no-map-gw -t none -u none -T none -U none \
      --dns "$(awk '{print $2; exit}' "$RESOLV")" -- \
      /usr/bin/sh -c 'printf "%s\n" "$0" | nft -f - && f=$1 && shift && exec "$@" 9<"$f"' \
      "$NFT" "$SECCOMP" "${BWRAP[@]}" "$@" || status=$?
elif [ "${EG_SANDBOX_DEV_SHARED_NET:-}" = 1 ]; then
  echo "WARNING: pasta missing, sharing the host network (development only)" >&2
  "${limits[@]}" env -i "${ENV[@]}" prlimit --fsize=2147483648 -- "${BWRAP[@]}" "$@" 9<"$SECCOMP" || status=$?
else
  echo "pasta not found: refusing to run without network isolation" >&2; exit 2
fi

# copy back refreshed login tokens only (never configuration), after a format check
for f in .claude/.credentials.json .codex/auth.json; do
  if [ -f "$RUNHOME/$f" ] && [ ! -L "$RUNHOME/$f" ] && ! cmp -s "$RUNHOME/$f" "$TEMPLATE/$f" 2>/dev/null; then
    if python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert isinstance(d, dict) and len(json.dumps(d)) < 100000' "$RUNHOME/$f" 2>/dev/null; then
      cp "$RUNHOME/$f" "$TEMPLATE/$f.new" && mv "$TEMPLATE/$f.new" "$TEMPLATE/$f"
    fi
  fi
done
exit $status
