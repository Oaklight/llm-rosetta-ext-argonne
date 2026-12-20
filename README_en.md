# llm-rosetta-ext-argonne

English | [中文](README_zh.md)

[llm-rosetta](https://github.com/Oaklight/llm-rosetta) extensions for Argonne National Laboratory services. Each extension is one self-contained folder under `packages/`, with its own name, version and tests.

> Extension wheels and their index are published in [GitHub releases](https://github.com/Oaklight/llm-rosetta-ext-argonne/releases). Released llm-rosetta core 0.14.0 supports this extension format.

## Extensions

<!-- extensions:start -->
| Logo | Id | Name | Summary | Shims | Maturity |
|---|---|---|---|---|---|
| <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/alcf/assets/alcf.svg" alt="" width="20" height="20"> | [`alcf`](packages/alcf) | ALCF (Argonne Leadership Computing Facility) | ALCF inference shims for the Metis, Minerva, Sophia and Tara clusters, with the Globus sign-in exchange and the `alcf` commands that add them to the gateway config. | `alcf_metis--chat_completions`, `alcf_minerva--chat_completions`, `alcf_sophia--chat_completions`, `alcf_tara--chat_completions` | stable |
| <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/amsc/assets/genesis.svg" alt="" width="20" height="20"> | [`amsc`](packages/amsc) | AmSC MAG (American Science Cloud) | American Science Cloud Model Access Gateway (MAG) shims for Chat Completions, Anthropic Messages, Responses, Gemini generate and embeddings, with the model-string rewriting MAG needs for effort and the flex tier. | `amsc--chat_completions`, `amsc--google_generate`, `amsc--messages`, `amsc--open_responses`, `amsc--embeddings` | experimental |
| <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/argo/assets/argo.svg" alt="" width="20" height="20"> | [`argo`](packages/argo) | Argo (Argonne) | Argo (Argonne) chat_completions, messages, open_responses and embeddings shims, the `llm-rosetta argo tunnel` SSH tunnel command, and the `migrate`/`config` commands that move an old argo-proxy deployment onto the gateway. | `argo--chat_completions`, `argo--messages`, `argo--open_responses`, `argo--embeddings` | stable |
| <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/asksage/assets/asksage.webp" alt="" width="20" height="20"> | [`asksage`](packages/asksage) | AskSage | AskSage (Argonne deployment) shims for the chat, responses, messages, Google generate and embeddings lanes, with the key-to-token exchange, plus the `migrate`/`config` commands that move an old asksage-proxy deployment onto the gateway. | `asksage--chat_completions`, `asksage--google_generate`, `asksage--messages`, `asksage--open_responses`, `asksage--embeddings` | beta |
<!-- extensions:end -->

Each folder's `README_en.md` and `README_zh.md` document its endpoints, credentials and caveats. This table is generated from the manifests by `scripts/gen_readme_table.py`; CI fails when it is stale. `HANDOVER.md` is the maintainer's guide for this repository.

## Install

Install llm-rosetta and its gateway in a Python 3.10+ environment, then point the extension installer at the Argonne index before installing by ID:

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


## Layout

```
README.md  HANDOVER.md  AGENTS.md  CONTRIBUTING.md
skills/                  guidance for coding agents (new-extension, review-extension)
scripts/                 repo-level checks; argo-tunnel.py is the generated single-file copy of the tunnel
.github/workflows/       CI
packages/
  <id>/                  one extension
    pyproject.toml       own name and version; pip installs it
    plugin.yaml          id, version, maturity, requires, provides
    README.md
    __init__.py          the folder is the package (imported as llm_rosetta_ext.<id>)
    provider.yaml        vendor manifest; shim lanes below it
    auth.py              credential exchange
    tests/
```

An extension is a `packages/<id>/` folder that holds `plugin.yaml`. Extensions never import each other. The history of the three former repositories (`llm-rosetta-shim-argo`, `-alcf`, `-asksage`) is kept: use `git log --follow <file>`.

## Checks

Run from the repository root, with an llm-rosetta core that has `llm_rosetta.extensions` on `PYTHONPATH` or installed:

```bash
python scripts/check_layout.py
python scripts/check_wheels.py
python scripts/build_index.py --relative --out /tmp/dist   # the index builds and parses
python -m llm_rosetta ext check packages/<id>
python -m pytest packages/<id>/tests
```
