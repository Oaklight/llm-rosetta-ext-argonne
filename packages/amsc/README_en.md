# <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/amsc/assets/genesis.svg" alt="AmSC logo" height="28"> amsc

English | [中文](README_zh.md)

Provider shims for the **American Science Cloud Model Access Gateway (MAG)**,
delivered as an **extension** (`llm_rosetta_ext.amsc`).

MAG is one host that fronts OpenAI, Amazon Bedrock, Google Vertex AI and
Microsoft Azure behind three compatible surfaces: OpenAI (Chat Completions,
Responses, embeddings), Anthropic Messages, and the Gemini API. This extension
gives llm-rosetta one shim per surface.

## Shims

| Shim | Format | Upstream path | Notes |
|:---|:---|:---|:---|
| `amsc--chat_completions` | `chat_completions` | `POST /v1/chat/completions` | Every chat family; model discovery through `/v1/models`. |
| `amsc--open_responses` | `open_responses` | `POST /v1/responses` | Returns `resp_` ids. |
| `amsc--messages` | `messages` | `POST /v1/messages` | Anthropic surface. Authenticates with `Authorization: Bearer` only; see *Messages*. |
| `amsc--google_generate` | `google_generate` | `POST /v1beta/models/{model}:generateContent` | Gemini dialect; `X-Goog-Api-Key`. No model-list endpoint. |
| `amsc--embeddings` | `embeddings` (`openai`) | `POST /v1/embeddings` | Keeps only `mode: embedding` rows from `/v1/models`. |

Host: `https://mag.genesis.americansciencecloud.org`.

## Credential

MAG issues a short-lived **personal access token (PAT)** from the myAmSC
dashboard. The shim reads `AMSC_TOKEN` by default; a provider entry's
`api_key` wins over it.

```jsonc
"providers": {
  "amsc": {
    "shim": "amsc--chat_completions",
    "api_key": "${AMSC_TOKEN}"
  }
}
```

The vendor's examples export it as `AMSC_TOKEN`; an environment that already
uses a different name (for example `AMSC_API_KEY`) can paste the PAT into the
provider entry instead.

The PAT is not scoped to a model list. A request is served only when the
project holds a spendable **allocation for the model's provider**
(`openai`, `amazon`, `google` or `microsoft`). A missing allocation is

```json
{"error":{"type":"amsc_provider_alloc_required",
          "message":"Project ... holds no spendable amazon allocation for this model's provider; it holds: openai."}}
```

The free `@cborg` models need no allocation. The shims classify this 403 as a
request refusal, so it is passed through instead of demoting the account or
rotating the key.

## Model strings

MAG names a model as `<base>[:<modifier>]...[@<provider>]`.

- **Provider**: `@openai`, `@amazon`, `@google`, `@microsoft`, `@cborg`. It
  picks the company that serves the model and the allocation bucket charged.
  Without a suffix the Chat, Responses and Messages routes choose a serving
  provider. The Gemini `generateContent` route does not: a base served by more
  than one provider answers 400 `amsc_provider_unresolved`, and the
  `X-AmSC-MAG-Provider` header does not change that (measured 2026-12-11), so
  the model string must carry `@provider`.
- **Effort**: `none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`.
- **Service tier**: `flex` (discounted, queued).
- **Compression**: `compact`, `compressed`, `nocompress`.

Examples: `gpt-6-luna:high:flex@openai`, `claude-haiku@amazon`,
`gemini-flash@google`.

MAG **ignores effort and service tier in the request body**; it reads the
model string or the `X-AmSC-MAG-Effort` / `X-AmSC-MAG-Service-Tier` headers
(measured 2026-12-11). The gateway does not set those headers, so the Chat,
Responses and Messages shims move the body's `reasoning_effort` /
`reasoning.effort` / `output_config.effort` and `service_tier` into the model
string, then remove the body field. A modifier the client already wrote in the
model string wins.

Known MAG issue (changelog, 2026-12-09): a **versioned** Claude name without a
provider does not take an effort modifier — `claude-haiku-5-5:high` returns 400
`amsc_invalid_model_modifier`. Use the family alias (`claude-haiku:high`) or
name a provider (`claude-haiku-5-5:high@amazon`). The shims do not add an effort
modifier to a versioned Claude name that has no provider.

### Surfaces are protocol-independent

Measured 2026-12-11: `gpt-5.6-luna@openai` answers 200 on
`/v1/chat/completions`, `/v1/responses`, `/v1/messages` (an Anthropic body) and
`/v1beta/models/...:generateContent` (a Gemini body), JSON and SSE alike. The
free `gemma-4@cborg` also answers on all four. Models on an unallocated bucket
(`claude-haiku-5-5@amazon`, `gemini-4-carbon@google`) reach the same 403
allocation gate on every surface, so no surface refuses a model family; the
only asymmetry is the Gemini route's provider resolution described above.

On a gateway lane, pin the provider by setting the lane's `upstream_model` to
the suffixed string (for example `gpt-5.6-luna@openai`). The gateway rewrites
the body model before conversion, so both a chat-source and a Gemini-source
request send the suffix; verified end to end through a local gateway on
2026-12-11. A base served by a single provider (`gemini-flash`) needs no
suffix.

### Provider support

| Model | Providers | Notes |
|:---|:---|:---|
| Claude | `amazon`, `google` | The web search tool works on `google`, not on `amazon`. |
| Codex / GPT | `openai`, `microsoft` | Codex uses the Responses surface. |
| Gemini | `google` | Gemini dialect is also on `amsc--google_generate`. |
| `gpt-oss-*` | `amazon` | |
| `inkling-*` | `cborg` | Free, hosted by Berkeley Lab; no allocation. |

The live `GET /v1/models` response is the authoritative catalogue for an
account. The catalogue lists every model the gateway knows, not only the ones
the project can pay for; the allocation check above decides service.

## Messages

MAG validates `Authorization: Bearer <PAT>` on `/v1/messages` and answers 401
to `x-api-key` (measured 2026-12-11). llm-rosetta's Messages credential scheme
sends `x-api-key`, so the leaf overrides the header name and the vendor's
`auth.py` returns `Bearer <PAT>` for this lane. Every other lane gets the raw
PAT and its base scheme adds the header it expects: Bearer for Chat, Responses
and embeddings, `x-goog-api-key` for Gemini. The operator still supplies the
raw PAT once.

The same exchange is attached to every lane and carries the provider form's
**Allocated providers** value into `AMSC_PROVIDERS`; see *Narrowing the fetched
catalogue*.

## Model discovery

Chat, Responses, Messages and embeddings read `GET /v1/models`. The catalogue
returns one row per modifier-expanded id and the internal `mag-bench-*`
endpoints, so the transforms keep the canonical rows (and, for embeddings, the
rows with `mode: embedding`). Append a modifier to a model name yourself when
you need one.

The Gemini route has no model list: `GET /v1beta/models` answers 404, and
`GET /v1/models` does not accept `X-Goog-Api-Key`. Add a model to the
`amsc--google_generate` provider from the MAG dashboard's *Copy model string*.
Whether MAG reads the Google `thinking_level` field is unverified; the effort
on this lane must be in the model name.

### Narrowing the fetched catalogue

The AmSC provider form has an **Allocated providers** input (comma-separated,
e.g. `openai,cborg`). The vendor's `auth.py` reads it from the provider entry
and publishes it as `AMSC_PROVIDERS`; the model-list hook reads that variable
when the admin fetches models. This is the extension-only bridge: the hook
never sees the provider entry, but the exchange does.

The fetch keeps those `@provider` rows, always keeps the free `@cborg` rows,
and keeps an unqualified alias only when one of its provider-qualified
siblings is allowed. Empty, unset or `*` lists every canonical model.

For a headless config, the same variable can be set in the gateway's
environment as the fallback:

```bash
export AMSC_PROVIDERS=openai,cborg
```

The filter does not change routing: a model still has to be added to a
provider entry, and MAG still refuses a bucket the project cannot pay for.
Changing the form value takes effect when the gateway rebuilds the provider
(the admin save's config reload); a running process that does not re-seed the
exchange needs a restart. That reload path was not verified.

## Install

```bash
llm-rosetta ext install amsc
# or a wheel:
llm-rosetta ext install <wheel>
```

## Requirements

- Python >= 3.10
- `llm-rosetta >= 0.14.0.dev56`
- A MAG PAT; an AmSC project approved for MAG, with an allocation for the
  providers you use

## Tests

```bash
python -m pytest packages/amsc/tests
```

## Live verification

Recorded 2026-12-11 against `https://mag.genesis.americansciencecloud.org` with
a PAT from a project holding only an `openai` allocation.

| Call | Result |
|:---|:---|
| `GET /v1/models` (Bearer) | 200, 1,674 rows; 1,608 `mode: chat`, 21 `mode: embedding`, 45 without a mode (bench endpoints and cborg models) |
| `POST /v1/chat/completions` `gpt-6-luna` | 200; `X-AmSC-MAG-Applied: model=gpt-6-luna@openai; provider=openai; effort=default` |
| `POST /v1/responses` `gpt-6-luna` | 200; `resp_` id; usage `input_tokens` / `output_tokens` |
| `POST /v1/embeddings` `text-embedding-3-large` | 200; 3,072 dimensions |
| `POST /v1/messages` `gpt-6-luna` with `Authorization: Bearer` | 200; Anthropic `type: message` body |
| `POST /v1/messages` with `x-api-key` | 401 `{"message":"Unauthorized"}` |
| `POST /v1beta/models/gemini-flash:generateContent` with `X-Goog-Api-Key` | authenticated; 403 `amsc_provider_alloc_required` (no google allocation) |
| `GET /v1beta/models` | 404 |
| Chat `gpt-6-luna@openai`, `gemma-4@cborg`, `gpt-oss-20b@cborg` | 200 |
| `gpt-5.6-luna@openai` on chat, Responses, Messages and Gemini `generateContent`, JSON and SSE | 200 in each dialect |
| `gpt-5.6-luna` with no provider on Gemini `generateContent` | 400 `amsc_provider_unresolved`; `X-AmSC-MAG-Provider` does not change it |
| Gateway lane with `upstream_model: gpt-5.6-luna@openai`, chat-source and Gemini-source | 200; without the suffix both answer 400 |
| Chat `@amazon`, `@google`, `@microsoft`; unqualified `gpt-oss-120b` | 403 `amsc_provider_alloc_required` |
| Chat `reasoning_effort=low`, body `service_tier=flex` | 200 but `effort=default`, `service_tier=standard`: the body is ignored |
| Chat `gpt-6-luna:low`, `gpt-6-luna:high:flex@openai`, `gpt-6-luna:compact@openai` | 200 with `effort=low`, `effort=high; service_tier=flex`, `compression=compact` |
| Chat with `X-AmSC-MAG-Effort: high` | 200, `effort=high` |

### End-to-end through the gateway

The same date, the five shims were loaded in a gateway instance
(`llm-rosetta gateway serve`) and every lane was called through it:

| Gateway request | Result |
|:---|:---|
| `POST /v1/chat/completions` `gpt-6-luna` with body `reasoning_effort: low` and `service_tier: flex` | 200; response `model` is `gpt-6-luna-low-flex` (the transform moved both into the model string) |
| `POST /v1/chat/completions` `gemma-4@cborg` | 200 (free cborg model) |
| `POST /v1/messages` `gpt-6-luna` | 200; the Bearer exchange produced the `Authorization` value MAG requires |
| `POST /v1/messages` with body `output_config: {effort: high}` | 200; response `model` is `gpt-6-luna-high@openai` |
| `POST /v1/responses` with body `reasoning: {effort: low}` | 200; response `model` is `gpt-6-luna-low@openai` |
| `POST /v1/embeddings` `text-embedding-3-large` | 200; 3,072 dimensions |
| `POST /v1beta/models/gemini-flash:generateContent` | 403 `amsc_provider_alloc_required`: `X-Goog-Api-Key` authenticated, the project has no google allocation |
| Admin fetch with the provider form field `providers: openai` (no `AMSC_PROVIDERS` in the process) | 200; 25 models — 10 `@openai`, 4 free `@cborg`, 11 unqualified GPT aliases; no `@amazon`, `@google` or `@microsoft`, proving the form → exchange → environment → hook path |

The provider entries used `shim: amsc--chat_completions`,
`amsc--open_responses`, `amsc--messages`, `amsc--google_generate` and
`amsc--embeddings`; the models were routed with `provider` /
`upstream_model` aliases so one gateway instance could exercise all five.

A second instance declared the Messages provider with no `api_key` and only
`AMSC_TOKEN` in the environment; the same request returned 200, so the vendor
exchange's `api_key_env` default reaches it. The five shims in the instance
above all authenticate through that one exchange: raw PAT for Chat, Responses,
embeddings and Gemini, `Bearer` for Messages.

What was **not** verified: a request served on `amazon`, `google` or
`microsoft` (the test project holds no allocation there), streaming through
the gateway (streaming against MAG directly was verified on all four
surfaces), and the Gemini `thinking_level` field.

## License

MIT — see [LICENSE](LICENSE).
