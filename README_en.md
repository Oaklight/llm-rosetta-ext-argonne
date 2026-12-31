# llm-rosetta-ext-argonne

English | [中文](README_zh.md)

[llm-rosetta](https://github.com/Oaklight/llm-rosetta) extensions for Argonne National Laboratory services. Each extension is one self-contained folder under `packages/`, with its own name, version and tests.

> Extension wheels and their index are published in [GitHub releases](https://github.com/Oaklight/llm-rosetta-ext-argonne/releases). Released llm-rosetta core 0.14.0 supports this extension format.

## Extensions

<!-- extensions:start -->
| Logo | Id | Name | Summary | Shims | Maturity |
|---|---|---|---|---|---|
| <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/alcf/assets/alcf.svg" alt="" width="20" height="20"> | [`alcf`](packages/alcf) | ALCF (Argonne Leadership Computing Facility) | ALCF inference shims for the Metis, Minerva, Sophia and Tara clusters and the federated endpoint, with the Globus sign-in exchange and the `alcf` commands that add them to the gateway config. | `alcf_metis--chat_completions`, `alcf_minerva--chat_completions`, `alcf_sophia--chat_completions`, `alcf_tara--chat_completions`, `alcf_federated--chat_completions` | stable |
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
README.md  README_en.md  README_zh.md  HANDOVER.md  AGENTS.md  CONTRIBUTING.md
skills/                  guidance for coding agents (new-extension, review-extension)
scripts/                 repo-level checks; argo-tunnel.py is the generated single-file copy of the tunnel
.github/workflows/       CI
packages/
  <id>/                  one extension; the folder is the package
    pyproject.toml       own name and version; pip installs it
    plugin.yaml          id, name, version, maturity, requires, provides, summary (en/zh)
    README.md            a symlink to README_en.md
    README_en.md  README_zh.md   English and Chinese docs, cross-linked
    __init__.py          the folder is the package (imported as llm_rosetta_ext.<id>, a PEP 420 namespace package)
    provider.yaml        vendor manifest (connection, logo, group, group_label, fields) — never a shim
    <type>/              one directory per model type: llm/, embeddings/, rerank/, decisions/ …
      provider.yaml      the lone lane of that type — or, once a second lane exists, the first moves down:
      <format>/          a lane directory per wire format (chat_completions, messages, open_responses, …)
        provider.yaml    the lane
        transforms.py    field-level transforms (optional)
    auth.py              optional credential exchange (vendor root; a leaf may override it)
    quota.py             optional allowance probe(s), PROBES (vendor root or a leaf)
    model_utils.py       optional shared model-list helper (reserved name)
    transport/           optional lane code; transport/__init__.py exposes TRANSPORTS
    tests/
```

The rules the core loader enforces:

1. A vendor directory is never a shim: its `provider.yaml` is the manifest, and every lane sits below it. Adding `name`/`model_type`/`format` to it turns it into a leaf and breaks every lane below.
2. A type directory is always present, even for a single-lane type (`llm/provider.yaml`). A `<format>/` level appears only when that type holds more than one lane; the first lane moves into `<type>/<format>/` when the second arrives. `llm-rosetta ext new` does this move for you.
3. `auth.py` and `quota.py` are executed as standalone modules: standard library only, no relative imports. `transforms.py` may use relative imports.
4. `llm_rosetta_ext` is a PEP 420 namespace: never an `__init__.py` at its top level, and extensions never import each other — the standard library and `llm_rosetta.contracts.*` only.

An extension is a `packages/<id>/` folder that holds `plugin.yaml`. `llm-rosetta ext new <id> --dest packages` scaffolds this shape, and `llm-rosetta ext check` validates it; both read the same templates that ship in llm-rosetta core under `authoring/_ext_template` and `authoring/_shim_template`. The two READMEs of this repository are kept in step by the language link at the top; the extension table between the markers is regenerated by `scripts/gen_readme_table.py`. The history of the three former repositories (`llm-rosetta-shim-argo`, `-alcf`, `-asksage`) is kept: use `git log --follow <file>`.

## Checks

Run from the repository root, with an llm-rosetta core that has `llm_rosetta.extensions` on `PYTHONPATH` or installed:

```bash
python scripts/check_layout.py
python scripts/check_wheels.py
python scripts/build_index.py --relative --out /tmp/dist   # the index builds and parses
python -m llm_rosetta ext check packages/<id>
python -m pytest packages/<id>/tests
```
