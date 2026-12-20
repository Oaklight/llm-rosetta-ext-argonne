# <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/amsc/assets/genesis.svg" alt="AmSC logo" height="28"> amsc

[English](README_en.md) | 中文

面向 **American Science Cloud Model Access Gateway (MAG)** 的 provider shim，
以**扩展**（`llm_rosetta_ext.amsc`）的形式提供。

MAG 是一个主机，在三种兼容的接口之后统一代理 OpenAI、Amazon Bedrock、Google Vertex AI 和
Microsoft Azure：OpenAI（Chat Completions、
Responses、embedding）、Anthropic Messages 和 Gemini API。本扩展
为 llm-rosetta 的每种接口提供一个 shim。

## Shims

| Shim | 格式 | 上游路径 | 说明 |
|:---|:---|:---|:---|
| `amsc--chat_completions` | `chat_completions` | `POST /v1/chat/completions` | 所有 chat 系列；通过 `/v1/models` 发现模型。 |
| `amsc--open_responses` | `open_responses` | `POST /v1/responses` | 返回 `resp_` id。 |
| `amsc--messages` | `messages` | `POST /v1/messages` | Anthropic 接口。仅使用 `Authorization: Bearer` 认证；见 *Messages*。 |
| `amsc--google_generate` | `google_generate` | `POST /v1beta/models/{model}:generateContent` | Gemini 方言；`X-Goog-Api-Key`。没有模型列表端点。 |
| `amsc--embeddings` | `embeddings` (`openai`) | `POST /v1/embeddings` | 只保留 `/v1/models` 中 `mode: embedding` 的行。 |

主机：`https://mag.genesis.americansciencecloud.org`。

## 凭据

MAG 从 myAmSC 仪表板签发一个短期有效的**个人访问令牌（PAT）**。
shim 默认读取 `AMSC_TOKEN`；provider 条目的
`api_key` 优先于它。

```jsonc
"providers": {
  "amsc": {
    "shim": "amsc--chat_completions",
    "api_key": "${AMSC_TOKEN}"
  }
}
```

厂商的示例将其导出为 `AMSC_TOKEN`；若环境中已
使用其他名称（例如 `AMSC_API_KEY`），可以改为把 PAT 粘贴到
provider 条目中。

PAT 不限定模型列表。只有当
项目持有**该模型所属 provider 的**可用**配额（allocation）**
（`openai`、`amazon`、`google` 或 `microsoft`）时，请求才会被服务。缺少配额时返回

```json
{"error":{"type":"amsc_provider_alloc_required",
          "message":"Project ... holds no spendable amazon allocation for this model's provider; it holds: openai."}}
```

免费的 `@cborg` 模型不需要配额。shim 将这个 403 归类为
请求被拒绝，因此会将其透传，而不是降级该账户或
轮换 key。

## 模型字符串

MAG 以 `<base>[:<modifier>]...[@<provider>]` 命名模型。

- **Provider**：`@openai`、`@amazon`、`@google`、`@microsoft`、`@cborg`。它
  决定由哪家公司提供该模型，以及扣费的配额桶。
  不带后缀时，Chat、Responses 和 Messages 路由会自行选择服务的
  provider。Gemini `generateContent` 路由则不会：由多个 provider
  提供服务的 base 会返回 400 `amsc_provider_unresolved`，而
  `X-AmSC-MAG-Provider` 头不能改变这一点（2026-12-11 实测），因此
  模型字符串必须带 `@provider`。
- **Effort**：`none`、`minimal`、`low`、`medium`、`high`、`xhigh`、`max`。
- **服务等级**：`flex`（折扣，排队）。
- **压缩**：`compact`、`compressed`、`nocompress`。

示例：`gpt-6-luna:high:flex@openai`、`claude-haiku@amazon`、
`gemini-flash@google`。

MAG **忽略请求体中的 effort 和服务等级**；它读取模型字符串
或 `X-AmSC-MAG-Effort` / `X-AmSC-MAG-Service-Tier` 头
（2026-12-11 实测）。网关不会设置这些头，因此 Chat、
Responses 和 Messages shim 会把请求体中的 `reasoning_effort` /
`reasoning.effort` / `output_config.effort` 和 `service_tier` 移入模型
字符串，然后删除请求体字段。客户端已在
模型字符串中写入的 modifier 优先。

MAG 已知问题（changelog，2026-12-09）：不带 provider 的**带版本** Claude 名称
不接受 effort modifier——`claude-haiku-5-5:high` 返回 400
`amsc_invalid_model_modifier`。请使用家族别名（`claude-haiku:high`），或
指定 provider（`claude-haiku-5-5:high@amazon`）。shim 不会为
没有 provider 的带版本 Claude 名称添加 effort
modifier。

### 各接口与协议无关

2026-12-11 实测：`gpt-5.6-luna@openai` 在
`/v1/chat/completions`、`/v1/responses`、`/v1/messages`（Anthropic 请求体）和
`/v1beta/models/...:generateContent`（Gemini 请求体）上均返回 200，JSON 和 SSE 皆然。
免费的 `gemma-4@cborg` 在这四个接口上也都能响应。位于未分配配额桶的模型
（`claude-haiku-5-5@amazon`、`gemini-4-carbon@google`）在每个接口上都会遇到同一个 403
配额门限，因此没有任何接口拒绝某个模型家族；唯一的
不对称之处是上文所述 Gemini 路由的 provider 解析。

在网关 lane 上，通过把该 lane 的 `upstream_model` 设为
带后缀的字符串（例如 `gpt-5.6-luna@openai`）来固定 provider。
网关在转换之前会改写请求体中的 model，因此 chat 源请求和 Gemini 源
请求都会发送该后缀；已于
2026-12-11 通过本地网关端到端验证。只由单一 provider 提供服务的 base（`gemini-flash`）无需
后缀。

### Provider 支持

| 模型 | Provider | 说明 |
|:---|:---|:---|
| Claude | `amazon`、`google` | web search 工具在 `google` 上可用，在 `amazon` 上不可用。 |
| Codex / GPT | `openai`、`microsoft` | Codex 使用 Responses 接口。 |
| Gemini | `google` | Gemini 方言也可通过 `amsc--google_generate` 使用。 |
| `gpt-oss-*` | `amazon` | |
| `inkling-*` | `cborg` | 免费，由 Berkeley Lab 托管；无需配额。 |

对某个账户而言，实时的 `GET /v1/models` 响应是权威目录。该目录
列出网关已知的所有模型，而不仅是项目付得起的那些；
是否提供服务由上述配额检查决定。

## Messages

MAG 在 `/v1/messages` 上校验 `Authorization: Bearer <PAT>`，并对
`x-api-key` 返回 401（2026-12-11 实测）。llm-rosetta 的 Messages 凭据方案
发送 `x-api-key`，因此叶子配置覆盖了头名称，厂商的
`auth.py` 为该 lane 返回 `Bearer <PAT>`。其他每个 lane 得到原始
PAT，由其 base 方案添加所需的头：Chat、Responses
和 embedding 使用 Bearer，Gemini 使用 `x-goog-api-key`。运维人员仍只需提供一次原始 PAT。

同一个交换逻辑挂在每个 lane 上，并把 provider 表单中的
**Allocated providers** 值带入 `AMSC_PROVIDERS`；见 *收窄拉取的目录*。

## 模型发现

Chat、Responses、Messages 和 embedding 读取 `GET /v1/models`。该目录
为每个经 modifier 展开的 id 返回一行，并包含内部的 `mag-bench-*`
端点，因此 transform 会保留规范行（对 embedding 则保留
`mode: embedding` 的行）。需要 modifier 时，请自行在模型名称后追加。

Gemini 路由没有模型列表：`GET /v1beta/models` 返回 404，
而 `GET /v1/models` 不接受 `X-Goog-Api-Key`。请从 MAG 仪表板的 *Copy model string* 把模型添加到
`amsc--google_generate` provider。
MAG 是否读取 Google 的 `thinking_level` 字段尚未验证；该 lane 上的
effort 必须写在模型名称中。

### 收窄拉取的目录

AmSC provider 表单有一个 **Allocated providers** 输入项（逗号分隔，
例如 `openai,cborg`）。厂商的 `auth.py` 从 provider 条目中读取它，
并将其发布为 `AMSC_PROVIDERS`；模型列表 hook 在管理端拉取模型时读取该变量。
这是仅限扩展的桥接方式：hook
看不到 provider 条目，但交换逻辑可以。

拉取时保留这些 `@provider` 行，始终保留免费的 `@cborg` 行，
并且仅当某个不带限定的别名其带 provider 限定的
同类项中有被允许的时才保留它。为空、未设置或 `*` 时，列出所有规范模型。

对于无界面（headless）配置，也可以在网关环境中设置同一变量
作为回退：

```bash
export AMSC_PROVIDERS=openai,cborg
```

该过滤不会改变路由：模型仍然必须添加到
provider 条目中，MAG 仍会拒绝项目付不起的桶。
修改表单值会在网关重建 provider 时生效
（管理端保存时的配置重载）；未重新注入
交换逻辑的运行中进程需要重启。该重载路径尚未验证。

## 安装

```bash
llm-rosetta ext install amsc
# or a wheel:
llm-rosetta ext install <wheel>
```

## 要求

- Python >= 3.10
- `llm-rosetta >= 0.14.0.dev56`
- 一个 MAG PAT；一个已获批使用 MAG 的 AmSC 项目，并且对
  你所使用的 provider 持有配额

## 测试

```bash
python -m pytest packages/amsc/tests
```

## 实机验证

记录于 2026-12-11，针对 `https://mag.genesis.americansciencecloud.org`，
使用的 PAT 来自一个仅持有 `openai` 配额的项目。

| 调用 | 结果 |
|:---|:---|
| `GET /v1/models` (Bearer) | 200，1,674 行；1,608 行 `mode: chat`，21 行 `mode: embedding`，45 行无 mode（bench 端点和 cborg 模型） |
| `POST /v1/chat/completions` `gpt-6-luna` | 200；`X-AmSC-MAG-Applied: model=gpt-6-luna@openai; provider=openai; effort=default` |
| `POST /v1/responses` `gpt-6-luna` | 200；`resp_` id；usage `input_tokens` / `output_tokens` |
| `POST /v1/embeddings` `text-embedding-3-large` | 200；3,072 维 |
| `POST /v1/messages` `gpt-6-luna`，带 `Authorization: Bearer` | 200；Anthropic `type: message` 请求体 |
| `POST /v1/messages`，带 `x-api-key` | 401 `{"message":"Unauthorized"}` |
| `POST /v1beta/models/gemini-flash:generateContent`，带 `X-Goog-Api-Key` | 已通过认证；403 `amsc_provider_alloc_required`（无 google 配额） |
| `GET /v1beta/models` | 404 |
| Chat `gpt-6-luna@openai`、`gemma-4@cborg`、`gpt-oss-20b@cborg` | 200 |
| `gpt-5.6-luna@openai` 在 chat、Responses、Messages 和 Gemini `generateContent` 上，JSON 和 SSE | 各方言均为 200 |
| `gpt-5.6-luna` 不带 provider，在 Gemini `generateContent` 上 | 400 `amsc_provider_unresolved`；`X-AmSC-MAG-Provider` 不能改变该结果 |
| 网关 lane，`upstream_model: gpt-5.6-luna@openai`，chat 源和 Gemini 源 | 200；不带后缀时两者均返回 400 |
| Chat `@amazon`、`@google`、`@microsoft`；不带限定的 `gpt-oss-120b` | 403 `amsc_provider_alloc_required` |
| Chat `reasoning_effort=low`，请求体 `service_tier=flex` | 200，但 `effort=default`、`service_tier=standard`：请求体被忽略 |
| Chat `gpt-6-luna:low`、`gpt-6-luna:high:flex@openai`、`gpt-6-luna:compact@openai` | 200，分别为 `effort=low`、`effort=high; service_tier=flex`、`compression=compact` |
| Chat 带 `X-AmSC-MAG-Effort: high` | 200，`effort=high` |

### 通过网关的端到端验证

同一日期，五个 shim 被加载到一个网关实例
（`llm-rosetta gateway serve`）中，并通过它调用了每个 lane：

| 网关请求 | 结果 |
|:---|:---|
| `POST /v1/chat/completions` `gpt-6-luna`，请求体带 `reasoning_effort: low` 和 `service_tier: flex` | 200；响应的 `model` 为 `gpt-6-luna-low-flex`（transform 把两者都移入了模型字符串） |
| `POST /v1/chat/completions` `gemma-4@cborg` | 200（免费 cborg 模型） |
| `POST /v1/messages` `gpt-6-luna` | 200；Bearer 交换逻辑生成了 MAG 所需的 `Authorization` 值 |
| `POST /v1/messages`，请求体带 `output_config: {effort: high}` | 200；响应的 `model` 为 `gpt-6-luna-high@openai` |
| `POST /v1/responses`，请求体带 `reasoning: {effort: low}` | 200；响应的 `model` 为 `gpt-6-luna-low@openai` |
| `POST /v1/embeddings` `text-embedding-3-large` | 200；3,072 维 |
| `POST /v1beta/models/gemini-flash:generateContent` | 403 `amsc_provider_alloc_required`：`X-Goog-Api-Key` 已通过认证，项目没有 google 配额 |
| 管理端拉取，provider 表单字段为 `providers: openai`（进程中没有 `AMSC_PROVIDERS`） | 200；25 个模型——10 个 `@openai`、4 个免费 `@cborg`、11 个不带限定的 GPT 别名；没有 `@amazon`、`@google` 或 `@microsoft`，证明了 表单 → 交换逻辑 → 环境变量 → hook 这条路径 |

所用的 provider 条目为 `shim: amsc--chat_completions`、
`amsc--open_responses`、`amsc--messages`、`amsc--google_generate` 和
`amsc--embeddings`；模型通过 `provider` /
`upstream_model` 别名路由，使一个网关实例可以覆盖全部五个 shim。

第二个实例声明了不带 `api_key` 的 Messages provider，环境中只有
`AMSC_TOKEN`；同一请求返回 200，说明厂商
交换逻辑的 `api_key_env` 默认值生效。上述实例中的五个 shim
都通过这一个交换逻辑认证：Chat、Responses、
embedding 和 Gemini 使用原始 PAT，Messages 使用 `Bearer`。

**未**验证的内容：在 `amazon`、`google` 或
`microsoft` 上提供服务的请求（测试项目在那里没有配额）、通过网关的
流式（直接对 MAG 的流式已在全部四个
接口上验证），以及 Gemini 的 `thinking_level` 字段。

## 许可证

MIT — 见 [LICENSE](LICENSE)。
