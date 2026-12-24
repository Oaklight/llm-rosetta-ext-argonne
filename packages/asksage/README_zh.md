# <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/asksage/assets/asksage.webp" alt="AskSage logo" height="40"> asksage

[English](README_en.md) | 中文

面向 [llm-rosetta](https://github.com/Oaklight/llm-rosetta) 的 AskSage provider shim,以**扩展**(`llm_rosetta_ext.asksage`)形式交付。

`asksage--*` shim 已在 0.14.0 中移出 llm-rosetta core([#666](https://github.com/Oaklight/llm-rosetta/issues/666));本扩展现在是它们唯一的来源。安装后,现有的 provider 条目保持原名(见*安装*)。

## Shims

| Shim | 模型类型 | 格式 |
|:---|:---|:---|
| `asksage--chat_completions` | `llm` | `chat_completions` |
| `asksage--open_responses` | `llm` | `open_responses` |
| `asksage--messages` | `llm` | `messages` |
| `asksage--google_generate` | `llm` | `google_generate` |
| `asksage--embeddings` | `embeddings` | `openai` |
| `asksage_query--chat_completions` | `llm` | `chat_completions`（仅文本，原生 `/server/query`） |

各通道默认都指向 Argonne AskSage 部署 `https://api.asksage.anl.gov`。只有标准通道不能满足需要的模型才应显式映射到原生 query 通道；Gemini 仍走 Google 通道。query 使用相同的账户密钥和邮箱，拒绝非文本输入。需要使用公共部署的 provider 可以覆盖 `base_url`；凭据交换使用该主机。

query 的 `base_url` 为部署的 `/server` 根路径，目录读取同源的 `/get-models?format=full`。可在 provider 设置 `"transport_options": {"persona": 1, "dataset": ["数据集名"], "limit_references": 1, "live": 0}`。`persona` 为正整数 ID（旧版部署也可用名称）；`dataset` 可为名称或名称列表；`limit_references` 为 0/1；`live` 为 0（关）、1（开）或 2（高级）。默认不指定 persona，不检索数据集，不联网。默认等待完整 JSON 后由网关输出 SSE；支持[新版原生协议](https://docs.asksage.ai/api-docs/redoc.html)的部署可设 `native_stream: true`，增量读取以 `@|@sep@|@` 分隔的 JSON 帧。该模式仅通过本地回环测试。Chat 响应使用上游 UUID 和 token 用量，`asksage` 字段保留引用和来源等元数据；带 URL 的引用映射为标准 Chat `annotations`；0.14.1 网关转换会丢弃顶层 `asksage` 字段，原始元数据仅保证在传输接口可用。此通道不支持文件、媒体输出或 `/query_with_file`。

`asksage--embeddings` 面向 asksage-proxy 手工添加在 `POST /server/openai/v1/embeddings` 的 embeddings lane(Oaklight/asksage-proxy PR #10),因此它的 base 与 chat lane 相同,都是 `/server/openai/v1` 根路径,它的 path 是 `/embeddings`。

`asksage--messages` 面向 `/server/anthropic`。2026-11-06 对 ANL 部署的实测显示,该路径以 HTTP 200 应答,返回的是 OpenAI `chat.completion` 主体而不是 Messages 信封,因此 ANL provider 应使用 `asksage--chat_completions`,让网关把客户端的 Messages 请求转换到上游 chat lane。

### 模型发现

与 OpenAI 兼容的 chat 和 Responses lane 使用 `GET /openai/v1/models`;Messages lane 使用 `GET /anthropic/v1/models`。Google lane 没有 `GET /v1beta/models`,embeddings lane 则完全没有列表端点,因此两者都读取原生目录 `GET /server/get-models?format=full`。

Google 转换只保留 `google-gemini-*` 条目。目录中其他 Google 厂商的行是 Vertex AI 上的 Claude 和 Veo,这个 `generateContent` lane 不提供它们。embeddings 转换始终提供文档记载的 `text-embedding-3-small`、`text-embedding-3-large` 和 `text-embedding-ada-002`,然后追加之后目录新增的任何 embedding 模型。

目录 URL 是绝对地址,因为它位于 lane 根路径之上。为公共部署覆盖 `base_url` 的 provider 也必须覆盖该 provider 的 `models_path`,例如 `https://api.asksage.ai/server/get-models?format=full`。

0.14 之前的写法 `asksage--openai_chat`、`asksage--openai_responses` 和 `asksage--anthropic` 不再解析:本包只注册规范名称。请把旧写法更新为上面的规范名称。

它们都使用 AskSage 的 API 密钥环境变量 `ASKSAGE_API_KEY`;`google_generate` leaf 把认证头覆盖为 `x-access-tokens`,`chat_completions` 和 `open_responses` leaf 增加字段重命名,`google_generate` 和 `embeddings` leaf 增加模型目录过滤。shim 的转换通过绝对名称导入 core。

## 凭据

AskSage 的推理 lane 使用一个短期访问 token,它由 `POST {host}/user/get-token-with-api-key` 用持有者从 AskSage 网站复制的账户密钥铸造。执行这一交换的 exchange 随本包提供:`auth.py`,位于厂商 manifest 旁,因此每个 leaf 都继承它。一个 shim 只提供一种凭据 exchange 形式,所以不再有 `token_command`。

exchange 负责以下内容:

- **账户密钥是它的输入。**把密钥放在 provider 的 `api_key` 中(或导出 `ASKSAGE_API_KEY`,manifest 把它命名为 shim 的 `api_key_env`)。两者是同一个输入——发往上游的是铸造出的 token,绝不是密钥。
- **主机是凭据的一部分。**token 针对 provider 的 `base_url` 的 origin 铸造,因此 ANL 部署和公共部署永远不会被混淆——正是这种不匹配曾让 `token_command` 部署以 `Key doesnt exist` 失败。
- **账户邮箱是必需的**,有三种提供方式,按优先级排列:provider 上的 **Account email** 字段(写入条目的 `auth_fields`)、手写的扁平 `email` 键,或网关环境中的 `ASKSAGE_TOKEN_EMAIL`。该字段在厂商 manifest 中声明,因此管理抽屉会把它渲染在 API 密钥旁边,一次 **Save** 同时写入两者——无需 CLI 步骤,也没有单独的记录:

  ```yaml
  fields:
    - key: email
      label: Account email
      placeholder: you@example.gov
      help: The address the AskSage account key was issued to.
  ```

  该字段没有标记为 `required`:后面的来源仍然有效,因此一个没有它就拒绝保存的表单会阻碍在别处提供该地址的部署。

token 会被缓存到临近其 `exp` claim 之前,因此一小时的刷新间隔不会每小时多一次往返。

2026-11-06 对 ANL 部署的实测:OpenAI lane 也直接接受原始账户密钥。`POST /server/openai/v1/chat/completions` 和 `POST /server/openai/v1/responses` 都以 200 应答并返回真实主体,而 `/server/openai/v1/embeddings` 通过认证后应答 503 `Embedding service unavailable`(在同一路径上,伪造的密钥会得到 `Token is invalid [2]` 信封,所以 503 来自服务,而不是凭据)。铸造 token 的默认行为不变。

### 类型化端点

在 `providers:` 下声明的 embeddings provider 与其 LLM lane 共享密钥环,因此 `asksage--embeddings` 由同一个铸造的 token 提供服务——一个条目覆盖所有 lane:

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

旧版 `embeddings_providers` 段没有可共享铸造的 `providers:` lane,因此其中需要铸造的条目仍会被自动禁用,并附带指出该段和修复方法的原因——把 provider 移到 `providers:`。

该结构中有两个键容易写错。在旧版 `embeddings_providers` 条目中,线路方言是 `format`,而不是 `embeddings_format`——后者不会被读取,条目会悄悄保持 `openai` 默认值。并且仅有 provider 不会解析任何东西:请求的 `model` 是在 `embeddings_models` 中查找的,因此没有该映射时,`POST /v1/embeddings` 会应答 `404 Unknown model: '<id>'. Configured: (none)`,并且从不调用上游。

## 安装

```bash
pip install "git+https://github.com/Oaklight/llm-rosetta-ext-argonne@asksage/v0.5.0#subdirectory=packages/asksage"
# or, from a built wheel:
llm-rosetta ext install <wheel>
```

llm-rosetta 通过 `llm_rosetta.extensions` entry point 发现该扩展并注册 `asksage--*` shim。

## 从 asksage-proxy 迁移

`asksage-proxy` 0.3 读取扁平的 `config.yaml`。本扩展提供把该部署迁移到网关上的命令:

```bash
llm-rosetta asksage init    [--api-key KEY]... [--email ADDRESS] [--models ID]... [--output PATH] [--force]
llm-rosetta asksage migrate [config.yaml] [--output PATH] [--force] [--print] [--no-probe]
llm-rosetta asksage config  [--path|--show|--edit] [PATH]
```

这些命令会调用 `llm-rosetta gateway config` 和 `llm-rosetta gateway paths`,因此需要 `llm-rosetta-gateway >= 0.14.1.dev3`。

`init` 写入 AskSage provider,默认不含任何模型;用 `--models`(可重复)声明 id,或在管理面板中添加。它不再探测目录。传入 `--email` 可把账户邮箱写入每个 provider 的 `auth_fields`;token exchange 首先读取该字段,因此之后无需环境变量。

`migrate` 把 `api_keys`(或已弃用的 `api_key`)映射为每个密钥一个 provider,把旧的权重保留在模型条目上,映射服务器 URL、主机、端口和超时,并把它们与本包的 `extensions.install` 声明一起合并到网关唯一的 `<ROOT>/config.jsonc`(权限 0600)中。其他厂商和模型会保留;合并时网关自身的 `server` 段也会保留,不存在单独的 AskSage 文件。全新的或 `--force` 的配置采用映射得到的主机、端口和超时。写出的配置是纯 JSON:合并会重写该文件,因此注释不会保留,`--print` 显示的带注释的头部也不会被存储。`--force` 会替换配置而不是合并。随后它会打印 `llm-rosetta-gateway` 命令,当旧文件带有 `cert_path` 时包含 `SSL_CERT_FILE`。模型列表来自旧的 `available_models.json` 缓存;没有它时,命令会发起一次免费的 `GET /models` 调用,除非给出 `--no-probe`。shim 的 token exchange 仍然需要账户邮箱:请在 provider 上设置 **Account email**(或 `ASKSAGE_TOKEN_EMAIL`),因为旧的 YAML 不带地址。

合法的空模型列表不会阻止迁移。如果模型发现失败，迁移会在写入配置前退出。请检查网络连接、CA 信任配置和凭据，或使用 `--no-probe` 离线迁移。

`config` 打印该配置中属于 AskSage 的子集,`--path` 打印它所在的位置,`--edit` 在 `$EDITOR` 中打开共享配置。

旧的 `asksage-proxy` 命令在 1.0 中不再作为服务器运行:它会打印上述步骤,仅在给出 `--run` 时才运行网关。

## 要求

- Python >= 3.10
- `llm-rosetta >= 0.14.0.dev56`
- `llm-rosetta-gateway >= 0.14.1.dev3`,用于 `asksage init`、`migrate` 和 `config` 所调用的 `llm-rosetta gateway config` 和 `llm-rosetta gateway paths` 子命令
- 网关环境中有 `ASKSAGE_TOKEN_API_KEY` / `ASK_SAGE_API` / `ASKSAGE_API_KEY` 之一,供随包提供的 exchange 铸造其 token

## 测试

```bash
python -m pytest packages/asksage/tests
```

命令测试会运行 `llm-rosetta gateway config` 和 `llm-rosetta gateway paths` 并读取网关的 `references` 块,因此需要 `llm-rosetta-gateway >= 0.14.1.dev3`;embeddings 测试还会导入 `llm_rosetta_gateway`。

## 实机验证

2026-11-06 对 ANL 部署的实测(上文的 `messages` 路径和原始密钥行为);`llm/messages/provider.yaml` 还记录了 2026-10-13 的一次探测,`llm/open_responses/provider.yaml` 记录了 2026-10-12 的一次验证(issue #899)。

2026-12-07 对 ANL 部署的实测:`GET /server/get-models?format=full` 返回 121 个模型,其中 30 个为 `vendor: Google`,16 个带有本 lane 所服务的 `google-gemini-*` 前缀。没有列出 embedding 模型,因此 embeddings 目录使用上文记载的基线。Google lane 对 `GET /server/google/v1beta/models` 返回 404。

## 许可证

MIT — 见 [LICENSE](LICENSE)。
