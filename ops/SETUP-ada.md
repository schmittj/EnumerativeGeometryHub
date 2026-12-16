# Setting up the daily run on ada (single user account, sandboxed agents)

## Threat model

The agents read untrusted text (papers, PDFs, web pages, READMEs) that may contain prompt injections, and they need the network (their APIs, web search). Whatever an agent process can read, it can in principle leak; whatever it can write, it can corrupt. Hence:

- Agents run only inside `ops/agent_sandbox.py` (`hub.run` refuses otherwise). Layers:
  - **network:** own network namespace via `pasta`. Internet yes. Host loopback, the host's abstract Unix sockets, other users' local services, private ranges and the ETH network are blocked by nftables inside the namespace, except the DNS servers.
  - **files:** bubblewrap with read-only `/usr`, a minimal `/etc`, private `/tmp`, `/run`, `/proc`, `/dev`. The job directory is read-only except `out/`. A fresh home per run is seeded from the template of *that engine only* (Codex never sees Claude's login and vice versa). Not visible: `/u/schmittj` (ssh keys, other projects), `/userdata`, the checkout and its deploy key.
  - **process:** new PID/IPC/UTS namespaces, `--new-session`, no capabilities, no nested user namespaces, a seccomp filter (no `keyctl`, `bpf`, `ptrace`, `userfaultfd`, `io_uring`, `mount`…), a cleared environment, a 2 GB file-size limit, and cgroup limits (8 GB RAM, 512 tasks, 4 CPUs).
- Only the engine's refreshed login token flows back from a run. It is read without following any symlink, size-capped, must keep the same JSON key structure, and is written atomically under a per-engine lock. Agent-written settings, hooks or shell files are discarded. API keys (if used) reach the agent only through the environment, never a command line.
- The agent logins are dedicated to this bot: separate accounts or API keys with spending caps. They are the one secret an agent can see.
- Publishing (validator, site build, `git push`) runs outside the sandbox and reads agent output only through `read_agent_json`, which rejects symlinks, FIFOs, hard links and oversized files. The push key is a deploy key for this repository only.
- Untrusted PDFs are converted by `pdftotext` inside a network-less sandbox with seccomp; without bubblewrap the pipeline refuses. All fetching by the publisher goes through one opener: HTTPS on port 443 only, the resolved address checked at connection time (no DNS rebinding), private and ETH addresses refused, no proxies.

Residual risks, knowingly accepted:
- A kernel exploit from inside the sandbox would yield the full account (same UID).
- The bot logins can be leaked and misused up to their spending caps.
- A prompt injection can still bias selection or wording within the validator's limits; the fact-check by a second model and reader corrections mitigate this.

## 1. Directories (mode 700)

```sh
EG=$HOME/.local/share/eg-hub
mkdir -p -m 700 $EG $EG/agent-template/claude/.claude $EG/agent-template/codex/.codex $EG/tools/bin
git clone git@github-eghub:schmittj/EnumerativeGeometryHub.git /userdata/schmittj/eghub   # after step 4
```

## 2. Agent CLIs (read-only in the sandbox; updated by hand)

```sh
T=$(mktemp -d) && curl -fsSL https://claude.ai/install.sh -o $T/install.sh && less $T/install.sh   # inspect
HOME=$T bash $T/install.sh && cp -L $T/.local/bin/claude $EG/tools/bin/claude
curl -fsSLO https://nodejs.org/dist/v22.23.4/node-v22.23.4-linux-x64.tar.xz     # check against SHASUMS256.txt
tar xf node-v22.23.4-linux-x64.tar.xz && mv node-v22.23.4-linux-x64 $EG/tools/node
$EG/tools/node/bin/npm install -g --prefix $EG/tools/node @openai/codex
chmod -R go-w,u-w $EG/tools
```

## 3. Bot logins (inside the sandbox, so the credentials land in the engine's template only)

`--login` keeps the terminal attached and accepts a new token file (and Claude's onboarding state); normal runs only accept refreshes of an existing token.

```sh
export EG_AGENT_TEMPLATE=$EG/agent-template EG_AGENT_TOOLS=$EG/tools
J=$(mktemp -d /userdata/schmittj/eg-login.XXXX) && mkdir $J/out
EG_JOBS_ROOT=/userdata/schmittj ops/agent_sandbox.py --login $J -- claude                       # /login with the bot account, then /exit
EG_JOBS_ROOT=/userdata/schmittj ops/agent_sandbox.py --login $J -- codex login --device-auth
ls -la $EG/agent-template/claude/.claude/.credentials.json $EG/agent-template/codex/.codex/auth.json
printf 'model = "gpt-6.3-astra"\n' > $EG/agent-template/codex/.codex/config.toml   # nothing else (no MCP servers)
rm -r -- "$J"
```

Alternatively, API keys with spending caps: `$EG/keys.env` (mode 600) with `ANTHROPIC_API_KEY=…` and `OPENAI_API_KEY=…`, and `EG_AGENT_KEYS=$EG/keys.env` in the crontab; each engine receives only its own key.

## 4. Push key (outside the sandbox)

```sh
ssh-keygen -t ed25519 -N '' -f ~/.ssh/eghub_deploy -C eghub-deploy
# GitHub: repository -> Settings -> Deploy keys -> add eghub_deploy.pub, allow write access
cat >> ~/.ssh/config <<'CFG'
Host github-eghub
  HostName github.com
  User git
  IdentityFile ~/.ssh/eghub_deploy
  IdentitiesOnly yes
CFG
```

## 5. Cron

cgroup limits (memory, tasks, CPU, 90 min runtime) need the user systemd instance. Under cron, set `XDG_RUNTIME_DIR` and ask ISG to enable lingering (`loginctl enable-linger schmittj`). With `EG_REQUIRE_CGROUP=1` the launcher refuses to run without them.

```
CRON_TZ=Europe/Zurich
EG_HUB_SANDBOX=1
EG_REQUIRE_CGROUP=1
EG_AGENT_TEMPLATE=/u/schmittj/.local/share/eg-hub/agent-template
EG_AGENT_TOOLS=/u/schmittj/.local/share/eg-hub/tools
XDG_RUNTIME_DIR=/run/user/<your uid, see: id -u>
*/15 2-7 * * 1-5  cd /userdata/schmittj/eghub && python3 -m hub.run daily  >> .work/cron.log 2>&1
0 7 * * 6         cd /userdata/schmittj/eghub && python3 -m hub.run weekly >> .work/cron.log 2>&1
```

## 6. Checks before enabling cron

```sh
J=$(mktemp -d /userdata/schmittj/eghub/.work/jobs/check.XXXX) && mkdir $J/out
EG_SANDBOX_ALLOW_SHELL=1 ops/agent_sandbox.py $J -- bash -c 'ls / /home /etc; ls /u /userdata 2>&1; grep -E "Cap|NoNew|Seccomp" /proc/self/status; env; curl -sI https://example.com | head -1; curl -m 3 http://127.0.0.1:22 || echo loopback-blocked; curl -m 3 https://www.math.ethz.ch || echo eth-blocked'
EG_HUB_SANDBOX=1 python3 -m hub.run daily --dry-run
```
