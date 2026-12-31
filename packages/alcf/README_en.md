# <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/alcf/assets/alcf.svg" alt="ALCF logo" height="40"> alcf

English | [中文](README_zh.md)

ALCF (Argonne Leadership Computing Facility) provider shims for [llm-rosetta](https://github.com/Oaklight/llm-rosetta), delivered as an **extension** (`llm_rosetta_ext.alcf`).

The `alcf_*` shims left llm-rosetta core in 0.14.0 ([#666](https://github.com/Oaklight/llm-rosetta/issues/666)); this extension is now their only source. Install it and existing provider entries keep their names (see *Install*).

## Shims

The names follow the parent's canonical `alcf_<cluster>--<format>` spelling: the
cluster sits in the provider segment and the segment after `--` is always the API
format. Every lane declares `group: alcf`, so the admin provider picker
shows a single `alcf` top level whose rows read `metis · chat_completions`,
`minerva · chat_completions`, `sophia · chat_completions`, `tara · chat_completions`
and `federated · chat_completions`.

| Shim | Base | Endpoint |
|:---|:---|:---|
| `alcf_metis--chat_completions` | `chat_completions` | `https://inference-api.alcf.anl.gov/resource_server/metis/api/v1` |
| `alcf_minerva--chat_completions` | `chat_completions` | `https://inference-api.alcf.anl.gov/resource_server/minerva/api/v1` |
| `alcf_sophia--chat_completions` | `chat_completions` | `https://inference-api.alcf.anl.gov/resource_server/sophia/vllm/v1` |
| `alcf_tara--chat_completions` | `chat_completions` | `https://inference-api.alcf.anl.gov/resource_server/tara/api/v1` |
| `alcf_federated--chat_completions` | `chat_completions` | `https://inference-api.alcf.anl.gov/api/federated/v1` |

The federated lane routes by model id across every ALCF cluster that serves it, so the same model name works regardless of where it is hosted. Its catalogue is an OpenAI-style envelope, so the model list keeps only entries that advertise a chat-capable protocol (`chat_completions`, `messages` or `responses`); the embeddings, triton-rpc and segmentation entries are dropped. NemoChonk and every other NemoChonk-family preview accept only `low`, `high` and `max` for `reasoning_effort`; anything else is rejected upstream with a 400, so the shim snaps `minimal`/`medium`/`xhigh` upward onto that ladder and clamps the rest of the ladder per model (see `model_reasoning` in the lane's manifest).

The pre-rename spellings (`alcf--metis`, `alcf--minerva`, `alcf--sophia`) no
longer resolve; use the canonical names above.

Model ID slugs come from a shared `model_list_transform` (framework-aware filtering; the federated lane filters on advertised API protocols instead).

## Credential

The Globus grant *is* this vendor's credential, and the package ships the
exchange that owns it: `auth.py`, beside the vendor manifest, so
all clusters and the federated endpoint authenticate alike. There is no static key and no argv: a
shim ships one form of its credential exchange.

The first sign-in is interactive and happens once per provider:

```bash
llm-rosetta alcf login --provider "<the provider's name>"
```

That prints a Globus URL and takes the code the page shows; from then on the
rotating refresh token keeps every lane served, at startup, on the gateway's
refresh interval and after an upstream 401.

The grant is stored where the vendor's own tooling keeps it —
`~/.globus/app/<client-id>/inference_app/tokens.json` — and written back in that
layout, so:

- an installation that already signed in with `alcf-ai` needs no step at all,
  and a container that mounts `~/.globus` is configured once for both;
- nothing needs to be exported into the environment; `ALCF_API_KEY` is no longer
  read, and a provider that still carries `token_command` keeps the old argv
  path only while its shim does.

In the admin panel the same flow is the provider's **Sign in** action: it
returns the URL and accepts the pasted code, so the gateway host needs no
loopback port and no browser.

ALCF enforces a *high-assurance* session policy. A grant that keeps renewing can
still be refused once the interactive authentication is too old; the upstream
401 names it. Sign in again when that happens — the exchange reports it as a
mint failure, not as a wrong key.

## Commands

```bash
llm-rosetta alcf init   [--cluster NAME]... [--models CLUSTER:ID]... [--output PATH] [--force]
llm-rosetta alcf config [PATH] [--path|--show|--edit]
llm-rosetta alcf login  [--provider NAME]
llm-rosetta alcf models [--cluster NAME]... [--json]
```

`init` merges one provider per selected lane (all four clusters by default; `--cluster federated` adds the federated endpoint) into the
gateway's single `<ROOT>/config.jsonc`. Other vendors, models and the gateway's
`server` section are kept; `--force` replaces the file instead of merging.
`--models` declares an id on a cluster; with no flag `init` writes providers
only, and models are added in the admin panel or with `alcf models` discovery.
Merging rewrites the file, so comments in an existing config are not preserved.

`config` prints the ALCF subset, `--path` prints where it lives, and `--edit`
opens the shared config in `$EDITOR`.

`login` runs the Globus sign-in and stores the grant where the gateway reads
it: the vendor file
`~/.globus/app/58fdd3bc-e1c3-4ce5-80ea-8d6b87cfb944/inference_app/tokens.json`
when it exists, otherwise `<ROOT>/data/shim-auth/<provider>/credential.json`.
One grant serves all four clusters. `models` lists each cluster's catalogue,
filtered by the framework that cluster serves; it needs a sign-in.

## Install

```bash
pip install "git+https://github.com/Oaklight/llm-rosetta-ext-argonne@alcf/v0.4.0#subdirectory=packages/alcf"
# or, from a built wheel:
llm-rosetta ext install <wheel>
```

llm-rosetta discovers the extension through the `llm_rosetta.extensions` entry point and registers the `alcf_<cluster>--chat_completions` shims.

## Requirements

- Python >= 3.10
- `llm-rosetta >= 0.14.0.dev40` (the extension's own dependency; `llm-rosetta-gateway >= 0.14.1.dev3` requires `llm-rosetta >= 0.14.1.dev0`)
- `llm-rosetta-gateway >= 0.14.1.dev3`: the `alcf init`, `alcf config`, `alcf login` and `alcf models` commands use its `gateway config`, `gateway paths` and `gateway credential` verbs
- No credential in the environment: the shipped exchange reads and renews the Globus grant in `~/.globus`, or the record under the gateway's data directory

## Tests

The tests invoke the gateway CLI, so install `llm-rosetta-gateway >= 0.14.1.dev3` with a compatible `llm-rosetta` (`>= 0.14.1.dev0`, such as the pinned `0.14.1.dev3` / `0.14.1.dev3` dev pair) and keep `llm-rosetta` on `PATH`.

```bash
python -m pytest packages/alcf/tests
```

## Live verification

No dated live-verification record was kept in the old README. `sophia/llm/provider.yaml` notes that the effort ladder was verified live 2026-10-13 with openai/gpt-oss-120b, issue #961.

`federated/llm/provider.yaml` records probes run 2026-12-31 against `https://inference-api.alcf.anl.gov/api/federated/v1`: `nemochonk-flash` and `nemochonk-nano` listed at `low`/`high`/`max` only, answered 200 on each rung and 400 on `none`/`minimal`/`medium`/`xhigh`, and stream with the reasoning field under `reasoning`.

`tara/llm/provider.yaml` records probes run 2026-12-06 against `https://inference-api.alcf.anl.gov/resource_server/tara/api/v1` and its `/models` catalog: `reasoning`→`reasoning_content` rename confirmed on streaming and batch responses for `inkling-bf16`, `nemotron-3-ultra`, `muse-spark-bf16` and `openai/gpt-oss-120b`; per-model `reasoning_effort` acceptance is encoded in `model_overrides` and gpt-oss is held to its published low..high ladder; tool calls round-trip for inkling/nemotron/muse-spark; `developer` role and `null` content round-trip accepted; harmony tool-call tokens observed on gpt-oss.

## License

MIT — see [LICENSE](LICENSE).
