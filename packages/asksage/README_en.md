# <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/asksage/assets/asksage.webp" alt="AskSage logo" height="40"> asksage

English | [中文](README_zh.md)

AskSage provider shims for [llm-rosetta](https://github.com/Oaklight/llm-rosetta), delivered as an **extension** (`llm_rosetta_ext.asksage`).

The `asksage--*` shims left llm-rosetta core in 0.14.0 ([#666](https://github.com/Oaklight/llm-rosetta/issues/666)); this extension is now their only source. Install it and existing provider entries keep their names (see *Install*).

## Shims

| Shim | Model type | Format |
|:---|:---|:---|
| `asksage--chat_completions` | `llm` | `chat_completions` |
| `asksage--open_responses` | `llm` | `open_responses` |
| `asksage--messages` | `llm` | `messages` |
| `asksage--google_generate` | `llm` | `google_generate` |
| `asksage--embeddings` | `embeddings` | `openai` |
| `asksage_query--chat_completions` | `llm` | `chat_completions` (text-only native `/server/query`) |

All leaves default to the Argonne AskSage deployment,
`https://api.asksage.anl.gov`, and keep that deployment's lane root below it:
`/server/openai/v1`, `/server/anthropic`, `/server/google/v1beta`. A provider
that needs the public deployment can override `base_url`; the host is part of
the credential exchange, so the mint follows the override.

Map individual models to `asksage_query--chat_completions` when the standard lanes cannot serve them. On 2026-12-21, `aws-bedrock-nova-lite-gov` returned `Unsupported model` on both Chat and Responses at ANL, but returned a structured tool call on native query. The query lane uses the same account key and email as the other lanes. It rejects non-text inputs and passes only structured tool calls to clients. Keep Gemini on `asksage--google_generate`.

**Native query configuration.** Set `base_url` to the deployment's `/server` root. The query transport posts JSON to `/query` with the exchanged token and reads the same origin's `/get-models?format=full` catalogue. A catalogue entry does not guarantee text or tool support. For example, to use retrieval, set `"transport_options": {"persona": 1, "dataset": ["your-dataset"], "limit_references": 1, "live": 0}` on this provider. `persona` is a positive ID (or a legacy deployment's persona name); `dataset` is a name or a non-empty list of names; `limit_references` is 0 (no retrieval) or 1; `live` is 0 (off), 1 (on), or 2 (premium). Defaults are the deployment persona, `none`, 0 and 0. The client cannot override these provider settings in its Chat body. An explicit system prompt supersedes the persona prompt.

**Streaming.** By default the transport waits for one JSON reply, then yields Chat chunks; the gateway serializes SSE and `[DONE]`. This is the path exercised by the ANL Nova fixture and the [legacy proxy](https://github.com/Oaklight/asksage-proxy/blob/v0.3.0/src/asksage_proxy/endpoints/chat.py). For deployments implementing the newer [Server API specification](https://docs.asksage.ai/api-docs/redoc.html), `"transport_options": {"native_stream": true}` opts streaming clients into its `text/plain` JSON frames separated by `@|@sep@|@`. Yield frames are forwarded before the final envelope; an upstream that replies with JSON instead is served buffered. The delimited mode has loopback coverage, not a live ANL verification.

System/developer instructions travel separately from text turns. Tool invocations and results in history retain execution references; Nova uses `input_schema`, other query models use `parameters`. Tool-shaped prose stays prose. On Chat replies the vendor UUID is the completion ID when available, token counts are normalized when supplied, and native references, citations, sources, provenance, usage and status are available under `asksage` (finish chunk for streams). The transport maps URL-bearing citations to standard Chat `message.annotations`. Gateway 0.14.1 preserves standard fields but its normal conversion drops the top-level `asksage` object; raw references and provenance are available at the transport boundary, not guaranteed on the client wire. Files, media output and `/query_with_file` are outside this lane.

`asksage--embeddings` targets the embeddings lane asksage-proxy adds by hand at
`POST /server/openai/v1/embeddings` (Oaklight/asksage-proxy PR #10), so its base
is the same `/server/openai/v1` root as the chat lane and its path is
`/embeddings`.

`asksage--messages` targets `/server/anthropic`.  Measured 2026-11-06 against
the ANL deployment, that path answers HTTP 200 with an OpenAI `chat.completion`
body rather than a Messages envelope, so an ANL provider should use
`asksage--chat_completions` and let the gateway convert the client's Messages
request into the upstream chat lane.

### Model discovery

The OpenAI-compatible chat and Responses lanes use `GET /openai/v1/models`;
the Messages lane uses `GET /anthropic/v1/models`.  The Google lane has no
`GET /v1beta/models`, and the embeddings lane has no list endpoint at all, so
both read the native catalogue at `GET /server/get-models?format=full`.

The Google transform keeps only `google-gemini-*` entries.  The catalogue's
other Google-vendor rows are Claude on Vertex AI and Veo, which this
`generateContent` lane does not serve.  The embeddings transform always offers
the documented `text-embedding-3-small`, `text-embedding-3-large` and
`text-embedding-ada-002`, then appends any embedding model a later catalogue
adds.

The catalogue URL is absolute because it sits above the lane root.  A provider
that overrides `base_url` for the public deployment must override the
provider's `models_path` as well, for example
`https://api.asksage.ai/server/get-models?format=full`.

The pre-0.14 spellings `asksage--openai_chat`, `asksage--openai_responses` and
`asksage--anthropic` no longer resolve: this package registers the canonical
names only. Update a legacy spelling to the canonical name above.

All use AskSage's API-key env `ASKSAGE_API_KEY`; the `google_generate` leaf
overrides the auth header to `x-access-tokens`, the `chat_completions` and
`open_responses` leaves add field renames, and the `google_generate` and
`embeddings` leaves add model-catalogue filters. The shim transforms import
core through absolute names.

## Credentials

AskSage's inference lanes take a short-lived access token minted by
`POST {host}/user/get-token-with-api-key` from the account key the holder copies
off the AskSage website. The exchange that performs that swap ships with this
package: `auth.py`, beside the vendor manifest, so every leaf
inherits it. A shim ships one form of its credential exchange, so there is no
`token_command` any more.

What the exchange owns:

- **The account key is its input.** Put the key in the provider's `api_key`
  (or export `ASKSAGE_API_KEY`, which the manifest names as the shim's
  `api_key_env`). Both are the same input — the minted token is what goes
  upstream, never the key.
- **The host is part of the credential.** The token is minted against the origin
  of the provider's `base_url`, so the ANL and public deployments can never be
  mixed up — the mismatch that made a `token_command` deployment fail with
  `Key doesnt exist`.
- **The account email is required**, and there are three ways to give it, in
  order of precedence: the **Account email** field on the provider (written into
  the entry's `auth_fields`), a hand-written flat `email` key, or
  `ASKSAGE_TOKEN_EMAIL` in the gateway's environment. The field is declared in
  the vendor manifest, so the admin drawer renders it beside the API key and one
  **Save** writes both — no CLI step and no separate record:

  ```yaml
  fields:
    - key: email
      label: Account email
      placeholder: you@example.gov
      help: The address the AskSage account key was issued to.
  ```

  The field is not marked `required`: the later sources still work, so a form
  that refused to save without it would block a deployment that supplies the
  address elsewhere.

The token is cached until shortly before its `exp` claim, so a one-hour refresh
interval does not buy a round trip per hour.

Measured 2026-11-06 against the ANL deployment: the raw account key is also
accepted directly by the OpenAI lanes.  `POST /server/openai/v1/chat/completions`
and `POST /server/openai/v1/responses` both answer 200 with a real body, and
`/server/openai/v1/embeddings` passes authentication and then answers 503
`Embedding service unavailable` (a bogus key gets the `Token is invalid [2]`
envelope on the same path, so the 503 is the service, not the credential).
The minted-token default is unchanged.

### Typed endpoints

An embeddings provider declared under `providers:` shares its LLM lane's key
ring, so `asksage--embeddings` is served by the same minted token — one entry
covers every lane:

```jsonc
{
  "providers": {
    "asksage": {
      "shim": "asksage--chat_completions",
      "api_key": "<account key>",
      "embeddings_shim": "asksage--embeddings"
    }
  },
  "models": {},
  "embeddings_models": { "text-embedding-3-small": "asksage" }
}
```

The legacy `embeddings_providers` section has no `providers:` lane to share the
mint from, so an entry there that mints is still auto-disabled with a reason
that names the section and the fix — move the provider to `providers:`.

Two keys in that shape are easy to get wrong. Inside a legacy
`embeddings_providers` entry the wire dialect is `format`, not
`embeddings_format` — the latter is not read and the entry silently keeps the
`openai` default. And the provider alone resolves nothing: a request's `model`
is looked up in `embeddings_models`, so without that mapping
`POST /v1/embeddings` answers `404 Unknown model: '<id>'. Configured: (none)`
and never calls upstream.

## Install

```bash
pip install "git+https://github.com/Oaklight/llm-rosetta-ext-argonne@asksage/v0.5.0#subdirectory=packages/asksage"
# or, from a built wheel:
llm-rosetta ext install <wheel>
```

llm-rosetta discovers the extension through the `llm_rosetta.extensions` entry point and registers the `asksage--*` shims.

## Migrating from asksage-proxy

`asksage-proxy` 0.3 read a flat `config.yaml`. This extension ships the commands
that move that deployment onto the gateway:

```bash
llm-rosetta asksage init    [--api-key KEY]... [--email ADDRESS] [--models ID]... [--output PATH] [--force]
llm-rosetta asksage migrate [config.yaml] [--output PATH] [--force] [--print] [--no-probe]
llm-rosetta asksage config  [--path|--show|--edit] [PATH]
```

These commands call `llm-rosetta gateway config` and `llm-rosetta gateway paths`, so they need `llm-rosetta-gateway >= 0.14.1.dev3`.

`init` writes the AskSage providers and no models by default; declare ids with
`--models` (repeatable) or add them in the admin panel. It no longer probes the
catalogue. Pass `--email` to write the account email into each provider's
`auth_fields`; the token exchange reads that field first, so no environment
variable is then needed.

`migrate` maps `api_keys` (or the deprecated `api_key`) to one provider per key,
keeps the legacy weights on the model entries, maps the server URL, host, port
and timeout, and merges them with the `extensions.install` declaration for this
package into the gateway's single `<ROOT>/config.jsonc` (mode 0600). Other
vendors and models are kept; when merging, the gateway's own `server` section
is kept too, and there is no separate AskSage file. A fresh or `--force` config
takes the mapped host, port and timeout. Written configs are plain JSON:
merging rewrites the file, so comments are not preserved, and the commented
header shown by `--print` is not stored. `--force` replaces the config instead
of merging. It then prints the `llm-rosetta-gateway` command, including
`SSL_CERT_FILE` when the legacy file carried a `cert_path`. The model list
comes from the old `available_models.json` cache; without it the command makes
one free `GET /models` call unless `--no-probe` is given. The shims' token
exchange still needs the account email: set **Account email** on the provider
(or `ASKSAGE_TOKEN_EMAIL`), because the legacy YAML carries no address.

A valid empty model list is accepted. If discovery fails, migration exits before writing the config. Check connectivity, CA trust and credentials, or pass `--no-probe` to migrate offline.

`config` prints the AskSage subset of that config, `--path` prints where it
lives, and `--edit` opens the shared config in `$EDITOR`.

The old `asksage-proxy` command stops being a server in 1.0: it prints these
steps and only runs the gateway when given `--run`.

## Requirements

- Python >= 3.10
- `llm-rosetta >= 0.14.0.dev56`
- `llm-rosetta-gateway >= 0.14.1.dev3` for the `llm-rosetta gateway config` and `llm-rosetta gateway paths` subcommands that `asksage init`, `migrate` and `config` call
- One of `ASKSAGE_TOKEN_API_KEY` / `ASK_SAGE_API` / `ASKSAGE_API_KEY` in the gateway's environment, for the shipped exchange to mint its token

## Tests

```bash
python -m pytest packages/asksage/tests
```

The command tests run `llm-rosetta gateway config` and `llm-rosetta gateway paths` and read the gateway's `references` block, so they need `llm-rosetta-gateway >= 0.14.1.dev3`; the embeddings tests also import `llm_rosetta_gateway`.

## Live verification

Measured 2026-11-06 against the ANL deployment (the `messages` path and the raw-key behaviour above); `llm/messages/provider.yaml` also records a probe of 2026-10-13, and `llm/open_responses/provider.yaml` a verification of 2026-10-12 (issue #899).

Measured 2026-12-07 against the ANL deployment: `GET /server/get-models?format=full` returned 121 models, 30 of them with `vendor: Google`, and 16 with the `google-gemini-*` prefix this lane serves. No embedding models were listed, so the embeddings catalogue uses the documented baseline above. The Google lane returned 404 for `GET /server/google/v1beta/models`.

## License

MIT — see [LICENSE](LICENSE).
