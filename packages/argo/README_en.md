# <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/argo/assets/argo.svg" alt="Argo logo" height="40"> argo

English | [中文](README_zh.md)

Argo (Argonne) provider shims for [llm-rosetta](https://github.com/Oaklight/llm-rosetta), delivered as an **extension** (`llm_rosetta_ext.argo`), plus the `llm-rosetta argo tunnel` SSH tunnel command that makes the endpoint reachable from outside the network.

The `argo--*` shims left llm-rosetta core in 0.14.0 ([#666](https://github.com/Oaklight/llm-rosetta/issues/666)); this extension is now their only source. Install it and existing provider entries keep their names (see *Install*).

The tunnel is described in [The tunnel](#the-tunnel-llm-rosetta-argo-tunnel).

## Shims

| Shim | Base | Endpoint |
|:---|:---|:---|
| `argo--chat_completions` | `chat_completions` | `https://apps.inside.anl.gov/argoapi/v1` |
| `argo--messages` | `messages` | `https://apps.inside.anl.gov/argoapi` |
| `argo--open_responses` | `open_responses` | `https://apps.inside.anl.gov/argoapi` |
| `argo--embeddings` | `openai` | `https://apps.inside.anl.gov/argoapi/v1/embeddings` |

Each shim carries the Argo-specific connection defaults, reasoning config, soft-error
patterns, and field/schema transforms (Gemini-via-Argo quirks, model-ID mapping).

`argo--embeddings` serves the OpenAI-compatible embeddings lane and filters the
shared `/argoapi/v1/models` catalogue down to the embedding models it serves.

The three chat-facing shims expose different slices of that same catalogue:
chat offers OpenAI and Google models, messages only Anthropic Claude, and
open_responses only OpenAI. The filters live in `model_utils.py`, so the admin
never offers a model on an endpoint that would refuse it.

## Install

```bash
pip install "git+https://github.com/Oaklight/llm-rosetta-ext-argonne@argo/v0.5.0#subdirectory=packages/argo"
# or, from a built wheel:
llm-rosetta ext install <wheel>
```

llm-rosetta discovers the extension through the `llm_rosetta.extensions` entry point and registers the `argo--*` shims; no import is needed in application code.

## Migrating from argo-proxy

`argo-proxy` 3.x read a flat `config.yaml`. This extension ships the commands
that move that deployment onto the gateway:

```bash
llm-rosetta argo init    [--user NAME] [--models MODEL] [--proxy URL] [--output PATH] [--force]
llm-rosetta argo migrate [config.yaml] [--output PATH] [--force] [--proxy URL] [--print]
llm-rosetta argo config  [--path|--show|--edit] [PATH]
```

`init` writes the three chat providers plus the embeddings provider, and no
models by default; name one with `--models` or add models in the admin panel.

`migrate` reads `config.yaml` (or the old search paths) and merges one provider
per Argo lane, the models it can name and the `extensions.install` declaration
for this package into the gateway's single `<ROOT>/config.jsonc` (mode 0600).
Other vendors, models and the gateway's own `server` section are kept; there is
no separate Argo file. Merging rewrites the file, so comments in an existing config are not preserved. `--force` replaces the config instead of merging. Then
it prints the `llm-rosetta-gateway` command. `--proxy` writes the tunnel's
`socks5://...` URL onto every provider, and `--print` renders the document
without writing it. The model list is not in the legacy file: after the first
start, use the admin panel's **Fetch models**.

`config` prints the Argo subset of that config, `--path` prints where it lives,
and `--edit` opens the shared config in `$EDITOR`.

The old `argo-proxy` command stops being a server in 4.0: it prints these
steps and only runs the gateway when given `--run`.

## Usage

```python
from llm_rosetta.shims import get_shim

shim = get_shim("argo--chat_completions")   # requires ARGO_API_KEY in the environment
print(shim.connection.base_url)
```

The pre-0.14 spellings `argo--openai_chat`, `argo--openai_responses` and
`argo--anthropic` no longer resolve to a shim: this package registers the
canonical names only. They remain in llm-rosetta as a spelling map, so an old
config canonicalises first and reaches the error naming this package. Update
the spelling to the canonical name above.

## The tunnel (`llm-rosetta argo tunnel`)

`apps.inside.anl.gov` resolves only inside the Argonne network, and the jump
host asks for Duo MFA on every new connection. The `llm-rosetta argo tunnel`
command owns that: one authenticated SSH master connection, one SOCKS5
forward on top of it, and a status you can branch on.

```bash
llm-rosetta argo tunnel auth [username] --target homes.cels.anl.gov   # the one MFA prompt
llm-rosetta argo tunnel start                                      # publish the SOCKS forward
llm-rosetta argo tunnel proxy-url                                  # socks5://127.0.0.1:10801
```

The same program is also one standalone file that needs no install (written below as `argo-tunnel`). The file is generated from `tunnel.py` by `scripts/sync_argo_tunnel_script.py` (at the repository root) and a test fails when the two drift:

```bash
curl -fsSLO https://raw.githubusercontent.com/Oaklight/llm-rosetta-ext-argonne/main/scripts/argo-tunnel.py
python argo-tunnel.py auth [username] --target homes.cels.anl.gov
```

`auth` takes the account name in ssh's own position, and everything else that
ssh takes: `--key/-i` for the private key, `--config/-F` for the config file,
`--jump/-J` for the hop. With an alias it inherits that stanza's user, key and
route, so `llm-rosetta argo tunnel auth --target homes.cels.anl.gov` needs no
other flag.

### Which machine it connects to

`--target` is an **ssh destination**, passed to ssh verbatim:

| `--target` | What ssh does |
|---|---|
| `homes.cels.anl.gov` | Uses a matching `~/.ssh/config` stanza if present — its `HostName`, `Port`, `IdentityFile`, and `ProxyJump` |
| `[username]@homes.cels.anl.gov` | Connects to that, exactly as `ssh [username]@homes.cels.anl.gov` would |
| *(omitted)* | Uses the `ssh_config` alias that maps to `homes.cels.anl.gov` if there is one; otherwise builds `homes.cels.anl.gov` through `logins.cels.anl.gov` |

With a target, no `-J` is passed unless you give `--jump`: an alias normally
carries its own `ProxyJump`, and overriding it would silently replace your
routing with this tool's guess. `--jump none` means a direct connection.

`--user` is applied as the login prefix on an **explicit** target too, which is
how ssh itself composes `[username]@homes.cels.anl.gov`. A target that already
carries a different account
(`--user someone --target other@homes.cels.anl.gov`) is refused rather than
silently losing one of them. With no `--user`, an alias is left bare so the
stanza's own `User` applies.

When no target is given at all, a one-label `ssh_config` alias whose `HostName`
is the default host (`Host homes` → `homes.cels.anl.gov`) is preferred over the
bare name — that is the stanza that carries the account, the key and the route.

Then point the Argo provider's `proxy` field at that URL:

```jsonc
{
  "providers": {
    "argo": {
      "type": "argo--chat_completions",
      "proxy": "socks5://127.0.0.1:10801",
      "api_key": "<your ANL username>"
    }
  }
}
```

`base_url` stays `https://apps.inside.anl.gov/argoapi/v1` — a **dynamic**
(SOCKS) forward, not a local `-L` one, so the hostname the shim declares is the
hostname the TLS certificate is checked against. A local forward would answer
on `127.0.0.1` and fail verification.

### Docker deployment

Run the tunnel on the Docker host, not inside the gateway container. The
container cannot use the host's `127.0.0.1`, and the tunnel needs the host's
SSH keys and an interactive terminal for Duo.

The tunnel does not need `llm-rosetta` or this extension installed. Use either
form below; both write the same tunnel profile and accept the same options.

The gateway must connect to the host address on its default route. The admin
panel shows it as **Host IP** under Network Diagnostics. For a Linux default
bridge, read the same value from Docker:

```bash
HOST_IP=$(docker network inspect bridge \
  --format '{{(index .IPAM.Config 0).Gateway}}')
```

Authenticate on the host and bind the forward to that address.

With the extension installed:

```bash
llm-rosetta argo tunnel auth [username] \
  --target homes.cels.anl.gov \
  --bind "$HOST_IP"
llm-rosetta argo tunnel proxy-url
```

Without `llm-rosetta`, use the standalone file:

```bash
curl -fsSLO https://raw.githubusercontent.com/Oaklight/llm-rosetta-ext-argonne/main/scripts/argo-tunnel.py
python argo-tunnel.py auth [username] \
  --target homes.cels.anl.gov \
  --bind "$HOST_IP"
python argo-tunnel.py proxy-url
```

The standalone file needs Python 3.10+ and `ssh`; it imports only the standard
library.

`auth` stores `--bind` in the tunnel profile; later `start`, `status` and
`stop` reuse it. If the gateway uses a Compose network instead of the default
bridge, use the Host IP from Network Diagnostics; its gateway is usually a
different `172.x.0.1` address.

Set the provider proxy to the printed URL:

```jsonc
"proxy": "socks5://172.17.0.1:10801"
```

Do not use `socks5://127.0.0.1:10801` in the container. The exchange treats a
non-loopback proxy as remote and does not probe it, so check the forward on the
host with:

```bash
llm-rosetta argo tunnel status
# or, without the CLI:
python argo-tunnel.py status
```

On a Linux host with ufw, allow the Docker bridge range to reach the port:

```bash
sudo ufw allow from 172.16.0.0/12 to any port 10801 proto tcp \
  comment 'Argo SOCKS for Docker'
```

For Docker Desktop, use `socks5://host.docker.internal:10801` in the provider
entry. The tunnel must listen on an address Docker Desktop can reach; if the
default loopback bind is not reachable, bind to a host interface address and
use that address instead.

If the gateway can use host networking, that removes the address translation:

```bash
docker run --network host \
  -v /path/to/config:/config \
  oaklight/llm-rosetta-gateway
```

Keep the tunnel's default `127.0.0.1:10801`, and set the provider proxy to
`socks5://127.0.0.1:10801`. Host networking is available on Docker Engine for
Linux and on Docker Desktop 4.34+ with the feature enabled. With Compose, set
`network_mode: host` and remove `ports`.

### What the admin panel shows

The shim ships an `auth.py` exchange beside its vendor manifest, so the Auth
tab has a credential section for it instead of only a key box:

| Panel state | Means | What the exchange checked |
|---|---|---|
| Connected | The account name is set and the tunnel answers | a loopback connect to the entry's SOCKS `proxy` |
| Needs sign-in | The proxy is declared but nothing listens | the same connect, refused — the message names the URL and `llm-rosetta argo tunnel auth` |
| Failing | No account name is configured | the message says to put the ANL username in the key field |

The exchange declares `consumes_key`: your ANL username **is** the credential,
so the key field stays and is not a second secret beside a minted one. It never
starts, stops or repairs the tunnel — the gateway has no terminal and `auth`
blocks on Duo — and it stores no record, so the install/sign-out actions are
not offered. A deployment with no `proxy` (a host already inside the network)
is not asked for a tunnel.

### Commands

| Command | Does | Prompts |
|---|---|---|
| `auth` | Opens the master connection (`ssh -M -N -f`), then adds the forward; reuses a live master without prompting; rolls back a master it created if the forward fails; starts the supervisor daemon unless `--no-daemon` is passed | yes, once |
| `start` | Adds the forward to the running master (`ssh -O forward -D`); idempotent | no |
| `stop` | Stops the supervisor daemon, then cancels the forward; the master stays authenticated | no |
| `status` | Prints `forwarding` / `idle` / `wedged` / `absent`; exit code 0 only for `forwarding` | no |
| `logout` | Stops the supervisor daemon, then drops the master and any forward on it | no |
| `proxy-url` | Prints the URL to paste into a provider config | no |

`auth` starts a detached supervisor process by default. Its loop checks the
master every 30 seconds and re-adds the forward if the master is still
authenticated but the forward dropped. It exits instead of prompting when the
master is absent or wedged, and after three consecutive failed checks. Pass
`--no-daemon` to `auth` to skip it. The supervisor log is
`tunnel/supervisor.log` under the tunnel's data directory
(`<state-dir>/tunnel/supervisor.log` when `--state-dir` is set). `stop` and
`logout` verify a recorded supervisor's command line through `/proc` on Linux
or `ps` on macOS/BSD; when neither can prove it, they refuse to signal the pid.

`status --json` prints the same state as one object, for a launcher:

```json
{"state": "forwarding", "proxy_url": "socks5://127.0.0.1:10801",
 "socket": "/home/user/.config/llm-rosetta-gateway/tunnel/ssh-1a2b3c4d5e6f",
 "target": "homes.cels.anl.gov", "jump": "[username]@logins.cels.anl.gov"}
```

### Where the socket lives, and how long it lasts

The CLI reads the effective SSH configuration with `ssh -G`. For the lifetime,
`--control-persist` takes precedence over `ARGO_TUNNEL_CONTROL_PERSIST`, then
`ssh_config`, then the default:

| | Your `ssh_config` sets it | You pass a flag / env | Neither |
|---|---|---|---|
| socket | `ControlPath` — used as given | `--state-dir` / `ARGO_TUNNEL_STATE_DIR`, or `--socket` / `ARGO_TUNNEL_SOCKET` for an exact path | `$XDG_CONFIG_HOME/llm-rosetta-gateway/tunnel/ssh-<hash>` (else `~/.config/…`) |
| lifetime | `ControlPersist` — used unless overridden | `--control-persist` / `ARGO_TUNNEL_CONTROL_PERSIST` | `0` (indefinite) |

`0` keeps the master alive indefinitely after its last session. Use `logout`
to close it, or set a finite lifetime such as `--control-persist 8h`.
An existing master keeps the lifetime it started with; restart it to apply a
new setting. SSH or network disconnections can still end the master.

```bash
llm-rosetta argo tunnel status --json   # "socket" tells you which one is in play
```

Three details worth knowing:

- **A `ControlMaster auto` you already configured is reused, not routed
  around.** If `ssh_config` names a `ControlPath`, that is the socket — a tool
  that invented its own would report `absent` while an authenticated master sat
  right there.
- **`ControlPersist` counts from the last *use*, not the last authentication.**
  A request through the forward counts. Measured: with `ControlPersist=20s`
  and traffic at t=12s, the master exited at t=33s — the deadline moved with
  the traffic. Under steady use the master does not expire; an idle one does.
  A request that is still in flight when the master exits fails; the next
  request needs `start` again, or `auth` if the master is gone.
- **Socket paths have a hard length limit** (`sun_path`, ~100 bytes). A deep
  `$HOME` would silently truncate; when the path it would use is too long the
  CLI stops and asks for a shorter `--state-dir` rather than guessing one.
- **The state directory must be `0700` and is created that way.** A missing one
  is created on first use; an existing one with looser permissions is refused
  with the exact `chmod 700 <dir>` to run. It is never changed automatically —
  a directory that happens to hold other things is not this tool's to tighten.

`--ssh-config FILE` reads an additional ssh config file (ssh still reads
`~/.ssh/config` itself).

### When the port is taken

A bound `--port` is checked **before** `auth` runs, so a conflict costs no MFA
prompt. The message names the address and, when the OS will say, the process
holding it:

```
error: SOCKS port 127.0.0.1:10801 is already in use by ssh (pid=2654558)
hint: Stop that listener. If it is an SSH master this tool no longer tracks,
      kill its pid; otherwise pick another port with --port.
```

A listening SOCKS server is never taken as proof that the forward is this
tool's: `status` reports `forwarding` only for a forward it recorded, and
`wedged` when something else holds the port. `llm-rosetta argo tunnel` never kills a
listener and never removes a socket it did not create.

`auth` also confirms the port actually listens after `ssh -O forward` returns
success, and reports it if it does not.

Re-entering an existing tunnel is not a conflict. The record of which forward
belongs to which socket is keyed by the socket, and changing `--target` or
`--config` moves the socket while the forward stays where it is. In that case
`auth` asks the master to add the forward again — `ssh -O forward` is
idempotent — and answers `forward already up` instead of demanding a second
Duo approval.

`auth` takes an account name in ssh's position (`auth [username]`). A subcommand
name there (`auth status`) is refused by name, because it would otherwise be
read as an account called `status` and fail as a login error.

`logout` closes only a master this tool can claim. The profile is the record,
but a live `ssh -M -S <our socket>` is the same fact read from the process
table (via `/proc`, Linux only), so a lost profile no longer leaves you unable
to close a master that `llm-rosetta argo tunnel` started.

### Configuration

Every command accepts `--target`, `--key`, `--config`, `--proxy`, `--host`,
`--jump`, `--user`, `--bind`, `--port`, `--control-persist` and `--state-dir`
before or after the subcommand, and reads the same names
from the environment as `ARGO_TUNNEL_HOST`, `ARGO_TUNNEL_JUMP`,
`ARGO_TUNNEL_USER`, `ARGO_TUNNEL_BIND`, `ARGO_TUNNEL_PORT`,
`ARGO_TUNNEL_SOCKET` and `ARGO_TUNNEL_CONTROL_PERSIST`. `ARGO_TUNNEL_JUMP=none`
drops the jump hop, for a host already inside the network.

The defaults are the Argonne pair: `homes.cels.anl.gov` through
`logins.cels.anl.gov`, port `10801` on `127.0.0.1`.

### Notes

- **Only `auth` prompts.** Everything else runs with `BatchMode=yes`, so a
  launcher or a unit file gets a failure instead of a hung process. If `auth`
  is run while a master is already up, it says so rather than asking for a
  second approval.
- **`wedged` is a real state.** A master that does not answer (as opposed to
  one that was never there) needs `logout` first; `start` refuses it rather
  than forwarding over a dead control socket.
- **Two goals need two masters.** The control socket path is derived from the
  target, the jump host and the port, so a second target does not silently
  reuse the first one's session.
- **Containers.** See [Docker deployment](#docker-deployment). Never bind
  `0.0.0.0`: SOCKS5 here has no authentication.

## Requirements

- Python >= 3.10
- `llm-rosetta >= 0.14.0.dev40`
- `llm-rosetta-gateway >= 0.14.1.dev3` for `migrate`, `init` and `config` (they read `gateway config show --json` references, resolve the default config path through `gateway paths --json`, and write through `gateway config apply --json`)
- `ARGO_API_KEY` in the environment at request time (or the provider entry's `api_key`: the ANL account name)
- for the tunnel: `ssh` on `PATH`, and an SSH account that reaches `homes.cels.anl.gov` through `logins.cels.anl.gov`. `llm-rosetta` itself is not needed for the tunnel: `tunnel.py` imports the standard library only.

## Tests

```bash
python -m pytest packages/argo/tests
```

## Live verification

No dated live-verification record was kept in the old README. The provider files carry these notes: the Anthropic thinking matrix was probed 2026-09-28 (`llm/messages/provider.yaml`), and the Responses echo fields were verified live 2026-10-12, issue #899 (`llm/open_responses/provider.yaml`).

## License

MIT — see [LICENSE](LICENSE).
