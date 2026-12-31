# <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/alcf/assets/alcf.svg" alt="ALCF logo" height="40"> alcf

[English](README_en.md) | 中文

面向 [llm-rosetta](https://github.com/Oaklight/llm-rosetta) 的 ALCF（Argonne Leadership Computing Facility）provider shim，以**扩展**（`llm_rosetta_ext.alcf`）的形式提供。

`alcf_*` shim 已在 0.14.0 中从 llm-rosetta 核心移除（[#666](https://github.com/Oaklight/llm-rosetta/issues/666)）；本扩展现在是它们唯一的来源。安装后，已有的 provider 条目保持原名（见*安装*）。

## Shims

名称遵循上游规范的 `alcf_<cluster>--<format>` 写法：cluster 位于 provider 段，
`--` 之后的段始终是 API 格式。每个 lane 均声明 `group: alcf`，
因此管理端的 provider 选择器只显示一个 `alcf` 顶层项，其下各行显示为 `metis · chat_completions`、
`minerva · chat_completions`、`sophia · chat_completions`、`tara · chat_completions` 和 `federated · chat_completions`。

| Shim | Base | Endpoint |
|:---|:---|:---|
| `alcf_metis--chat_completions` | `chat_completions` | `https://inference-api.alcf.anl.gov/resource_server/metis/api/v1` |
| `alcf_minerva--chat_completions` | `chat_completions` | `https://inference-api.alcf.anl.gov/resource_server/minerva/api/v1` |
| `alcf_sophia--chat_completions` | `chat_completions` | `https://inference-api.alcf.anl.gov/resource_server/sophia/vllm/v1` |
| `alcf_tara--chat_completions` | `chat_completions` | `https://inference-api.alcf.anl.gov/resource_server/tara/api/v1` |
| `alcf_federated--chat_completions` | `chat_completions` | `https://inference-api.alcf.anl.gov/api/federated/v1` |

联邦通道按模型 id 跨集群路由：同一模型名无论托管在哪个集群都能用。其目录是 OpenAI 风格的信封，因此模型列表只保留声明了聊天类协议（`chat_completions`、`messages` 或 `responses`）的条目；embedding、triton-rpc 和分割模型会被过滤。NemoChonk 及同系列预览版只接受 `reasoning_effort` 的 `low`、`high`、`max`，其余值会被上游直接 400，因此本扩展把 `minimal`/`medium`/`xhigh` 向上对齐到该阶梯，并按模型约束其余档位（见该通道 manifest 中的 `model_reasoning`）。

重命名之前的写法（`alcf--metis`、`alcf--minerva`、`alcf--sophia`）
已不再解析；请使用上面的规范名称。

模型 ID slug 来自共享的 `model_list_transform`（按框架过滤；联邦通道改为按声明的 API 协议过滤）。

## 凭据

Globus grant *就是*该厂商的凭据，本包自带负责它的
交换逻辑：`auth.py`，与厂商 manifest 放在一起，
因此四个 cluster 的认证方式相同。没有静态 key，也没有 argv：一个
shim 只提供一种形式的凭据交换。

首次登录是交互式的，每个 provider 只需进行一次：

```bash
llm-rosetta alcf login --provider "<the provider's name>"
```

该命令会打印一个 Globus URL，并接收页面显示的代码；此后，
轮换的 refresh token 会让每个 cluster 持续可用，包括启动时、按网关的
刷新间隔，以及上游返回 401 之后。

该 grant 存放在厂商自己的工具保存它的位置——
`~/.globus/app/<client-id>/inference_app/tokens.json`——并以相同的
布局写回，因此：

- 已经用 `alcf-ai` 登录过的安装无需任何额外步骤，
  挂载了 `~/.globus` 的容器也只需配置一次，两者共用；
- 无需向环境中导出任何内容；`ALCF_API_KEY` 不再被
  读取，仍带有 `token_command` 的 provider 只在其 shim 仍支持时
  才保留旧的 argv 路径。

在管理面板中，同一流程对应 provider 的 **Sign in** 操作：它
返回 URL 并接受粘贴的代码，因此网关主机不需要
回环端口，也不需要浏览器。

ALCF 强制执行*高保证*（high-assurance）会话策略。持续续期的 grant
在交互式认证过旧时仍可能被拒绝；上游的
401 会指明这一点。出现这种情况时请重新登录——该交换逻辑会将其报告为
签发（mint）失败，而不是 key 错误。

## 命令

```bash
llm-rosetta alcf init   [--cluster NAME]... [--models CLUSTER:ID]... [--output PATH] [--force]
llm-rosetta alcf config [PATH] [--path|--show|--edit]
llm-rosetta alcf login  [--provider NAME]
llm-rosetta alcf models [--cluster NAME]... [--json]
```

`init` 为每个选定的 cluster（默认全部四个集群；`--cluster federated` 可加入联邦端点）合并一个 provider，写入
网关唯一的 `<ROOT>/config.jsonc`。其他厂商、模型以及网关的
`server` 部分会保留；`--force` 会替换该文件而不是合并。
`--models` 在某个 cluster 上声明一个 id；不带该标志时 `init` 只写入
provider，模型需在管理面板中添加，或通过 `alcf models` 发现。
合并会重写该文件，因此已有配置中的注释不会保留。

`config` 打印 ALCF 子集，`--path` 打印其所在位置，`--edit`
在 `$EDITOR` 中打开共享配置。

`login` 执行 Globus 登录，并把 grant 存放到网关读取它的位置：
若厂商文件
`~/.globus/app/58fdd3bc-e1c3-4ce5-80ea-8d6b87cfb944/inference_app/tokens.json`
存在则存到该文件，否则存到 `<ROOT>/data/shim-auth/<provider>/credential.json`。
一个 grant 服务全部四个 cluster。`models` 列出每个 cluster 的目录，
并按该 cluster 所提供的框架过滤；它需要先登录。

## 安装

```bash
pip install "git+https://github.com/Oaklight/llm-rosetta-ext-argonne@alcf/v0.4.0#subdirectory=packages/alcf"
# or, from a built wheel:
llm-rosetta ext install <wheel>
```

llm-rosetta 通过 `llm_rosetta.extensions` entry point 发现该扩展，并注册 `alcf_<cluster>--chat_completions` shim。

## 要求

- Python >= 3.10
- `llm-rosetta >= 0.14.0.dev40`（扩展自身的依赖；`llm-rosetta-gateway >= 0.14.1.dev3` 要求 `llm-rosetta >= 0.14.1.dev0`）
- `llm-rosetta-gateway >= 0.14.1.dev3`：`alcf init`、`alcf config`、`alcf login` 和 `alcf models` 命令使用其 `gateway config`、`gateway paths` 和 `gateway credential` 动词
- 环境中无需凭据：自带的交换逻辑读取并续期 `~/.globus` 中的 Globus grant，或网关数据目录下的记录

## 测试

测试会调用网关 CLI，因此请安装 `llm-rosetta-gateway >= 0.14.1.dev3` 以及兼容的 `llm-rosetta`（`>= 0.14.1.dev0`，例如固定的 `0.14.1.dev3` / `0.14.1.dev3` 开发版组合），并保证 `llm-rosetta` 在 `PATH` 中。

```bash
python -m pytest packages/alcf/tests
```

## 实机验证

旧 README 中没有保留带日期的实机验证记录。`sophia/llm/provider.yaml` 注明，effort 梯度已于 2026-10-13 使用 openai/gpt-oss-120b 实机验证，issue #961。

`tara/llm/provider.yaml` 记录了 2026-12-06 针对 `https://inference-api.alcf.anl.gov/resource_server/tara/api/v1` 及其 `/models` 目录所做的探测：在 `inkling-bf16`、`nemotron-3-ultra`、`muse-spark-bf16` 和 `openai/gpt-oss-120b` 上，流式和批量响应均确认了 `reasoning`→`reasoning_content` 的重命名；各模型对 `reasoning_effort` 的接受情况编码在 `model_overrides` 中，gpt-oss 限定在其公布的 low..high 梯度内；inkling/nemotron/muse-spark 的 tool call 可完整往返；`developer` 角色和 `null` content 的往返均被接受；在 gpt-oss 上观察到 harmony tool-call token。

## 许可证

MIT — 见 [LICENSE](LICENSE)。
