# llm-rosetta-ext-argonne

[English](README_en.md) | 中文

面向 Argonne 国家实验室服务的 [llm-rosetta](https://github.com/Oaklight/llm-rosetta) 扩展。每个扩展是 `packages/` 下一个自包含的文件夹,有自己的名称、版本和测试。

> 扩展的 wheel 和索引发布在 [GitHub releases](https://github.com/Oaklight/llm-rosetta-ext-argonne/releases)。已发布的 llm-rosetta core 0.14.0 支持这种扩展格式。

## 扩展列表

<!-- extensions:start -->
| Logo | Id | Name | Summary | Shims | Maturity |
|---|---|---|---|---|---|
| <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/alcf/assets/alcf.svg" alt="" width="20" height="20"> | [`alcf`](packages/alcf) | ALCF (Argonne Leadership Computing Facility) | ALCF inference shims for the Metis, Minerva, Sophia and Tara clusters, with the Globus sign-in exchange and the `alcf` commands that add them to the gateway config. | `alcf_metis--chat_completions`, `alcf_minerva--chat_completions`, `alcf_sophia--chat_completions`, `alcf_tara--chat_completions` | stable |
| <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/amsc/assets/genesis.svg" alt="" width="20" height="20"> | [`amsc`](packages/amsc) | AmSC MAG (American Science Cloud) | American Science Cloud Model Access Gateway (MAG) shims for Chat Completions, Anthropic Messages, Responses, Gemini generate and embeddings, with the model-string rewriting MAG needs for effort and the flex tier. | `amsc--chat_completions`, `amsc--google_generate`, `amsc--messages`, `amsc--open_responses`, `amsc--embeddings` | experimental |
| <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/argo/assets/argo.svg" alt="" width="20" height="20"> | [`argo`](packages/argo) | Argo (Argonne) | Argo (Argonne) chat_completions, messages, open_responses and embeddings shims, the `llm-rosetta argo tunnel` SSH tunnel command, and the `migrate`/`config` commands that move an old argo-proxy deployment onto the gateway. | `argo--chat_completions`, `argo--messages`, `argo--open_responses`, `argo--embeddings` | stable |
| <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/asksage/assets/asksage.webp" alt="" width="20" height="20"> | [`asksage`](packages/asksage) | AskSage | AskSage (Argonne deployment) shims for the chat, responses, messages, Google generate and embeddings lanes, with the key-to-token exchange, plus the `migrate`/`config` commands that move an old asksage-proxy deployment onto the gateway. | `asksage--chat_completions`, `asksage--google_generate`, `asksage--messages`, `asksage--open_responses`, `asksage--embeddings` | beta |
<!-- extensions:end -->

每个文件夹的 `README.md` 记录了自己的端点、凭证和注意事项。本表由 `scripts/gen_readme_table.py` 从清单生成;CI 会在它过期时失败。`HANDOVER.md` 是本仓库的维护者指南。

## 安装

在 Python 3.10+ 环境中安装 llm-rosetta 及其 gateway,然后把扩展安装器指向 Argonne 索引,再按 id 安装:

```bash
python -m pip install 'llm-rosetta==0.14.0' 'llm-rosetta-gateway==0.14.0'
export LLM_ROSETTA_EXTENSION_INDEX=https://github.com/Oaklight/llm-rosetta-ext-argonne/releases/latest/download/index.json

llm-rosetta ext install argo          # newest compatible version, by id
llm-rosetta ext install alcf --version 0.6.0
llm-rosetta ext list                  # check that installed extensions are loaded
llm-rosetta ext update                # every installed extension
```

An ID is looked up in the release `index.json`, written by the *Release* workflow. The index records each wheel's SHA-256, Python and core requirements, and listing metadata generated from the extension and git. Set `$LLM_ROSETTA_EXTENSION_INDEX` as above or pass `--index URL_OR_FILE` to the installer. For reproducible installs, use a [tagged release](https://github.com/Oaklight/llm-rosetta-ext-argonne/releases) index instead of `latest`.

A single wheel installs without the index (`llm-rosetta ext install <wheel-or-url> [--sha256 <digest>]`), and the standard-library installer needs no pip, so it works in the Nuitka binary. The repository is published at `https://github.com/Oaklight/llm-rosetta-ext-argonne`.


## 目录结构

```
README.md  README_en.md  README_zh.md  HANDOVER.md  AGENTS.md  CONTRIBUTING.md
skills/                  给编码代理的指引(new-extension、review-extension)
scripts/                 仓库级检查;argo-tunnel.py 是隧道的单文件生成副本
.github/workflows/       CI
packages/
  <id>/                  一个扩展;文件夹即包
    pyproject.toml       自己的名称和版本;可用 pip 安装
    plugin.yaml          id、name、version、maturity、requires、provides、summary(英/中)
    README.md
    __init__.py          文件夹即包(导入名为 llm_rosetta_ext.<id>,PEP 420 命名空间包)
    provider.yaml        厂商清单(connection、logo、group、group_label、fields)——永远不是 shim
    <type>/              每种模型类型一个目录:llm/、embeddings/、rerank/、decisions/ …
      provider.yaml      该类型唯一的 lane——如果后来出现第二个 lane,则移到:
      <format>/          每种 wire 格式一个 lane 目录(chat_completions、messages、open_responses …)
        provider.yaml    这个 lane
        transforms.py    字段级转换(可选)
    auth.py              可选的凭证交换(厂商根目录;叶子可覆盖)
    quota.py             可选的额度探针 PROBES(厂商根目录或叶子)
    model_utils.py       可选的共享模型列表助手(保留名)
    transport/           可选的 lane 代码;transport/__init__.py 暴露 TRANSPORTS
    tests/
```

核心加载器强制的规则:

1. 厂商目录永远不是 shim:它的 `provider.yaml` 是清单,lane 都在它下面。给它加 `name`/`model_type`/`format` 会让它变成叶子,下面的所有 lane 都会加载失败。
2. 类型目录一定存在,即使该类型只有一个 lane(`llm/provider.yaml`)。只有当该类型出现第二个 lane 时才出现 `<format>/` 这一层;第一个 lane 会在第二个加入时移入 `<type>/<format>/`。`llm-rosetta ext new` 会自动完成这个移动。
3. `auth.py` 和 `quota.py` 作为独立模块执行:只能用标准库,不能用相对导入。`transforms.py` 可以用相对导入。
4. `llm_rosetta_ext` 是 PEP 420 命名空间:顶层不能有 `__init__.py`,扩展之间不互相导入——只用标准库和 `llm_rosetta.contracts.*`。

一个扩展就是 `packages/<id>/` 下含有 `plugin.yaml` 的文件夹。`llm-rosetta ext new <id> --dest packages` 按此结构脚手架,`llm-rosetta ext check` 负责校验;两者读的是同一份模板(core 里的 `authoring/_ext_template` / `_shim_template`)。三个旧仓库(`llm-rosetta-shim-argo`、`-alcf`、`-asksage`)的历史保留:用 `git log --follow <file>` 查看。

## 检查

在仓库根目录运行,需要本机装有带 `llm_rosetta.extensions` 的 llm-rosetta core(或把它加进 `PYTHONPATH`):

```bash
python scripts/check_layout.py
python scripts/check_wheels.py
python scripts/build_index.py --relative --out /tmp/dist   # the index builds and parses
python -m llm_rosetta ext check packages/<id>
python -m pytest packages/<id>/tests
```
