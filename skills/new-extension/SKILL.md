---
name: new-extension
description: Add a new extension folder under packages/ (shim, sidecar, transport) following this repo's layout.
---

1. Pick an id (lowercase letters, digits and underscores, starting with a letter, not reserved; the shim names it generates, e.g. `<id>--chat_completions`, must not equal a core built-in shim name), then run `llm-rosetta ext new <id> --dest packages` (add `--provides transports` or `--provides commands --verb VERB` for those parts; `--format` picks the shim lane). Do not copy an existing folder.
2. Edit `plugin.yaml` (`summary`, `maturity`, `requires`, `provides`) and `pyproject.toml` (description; keep the `llm_rosetta_ext.<id>` package-dir and entry point; `requires-python = ">=3.10"`). Add `__version__ = "0.1.0"` to `__init__.py`: the scaffold leaves it out, and `scripts/check_layout.py` requires the versions to agree.
3. Edit the `provider.yaml` files: for the `shims` kind, a vendor `provider.yaml` and one leaf at `llm/provider.yaml` (`format:` is declared inside; a `<format>/` folder appears only when a second lane of that model type is added, and other model types use their own directory such as `embeddings/`). Declare every credential field the user must supply.
4. Import only stdlib and `llm_rosetta.contracts.*`.
5. Add tests. Run `python scripts/check_layout.py` and `llm-rosetta ext check packages/<id>`.
6. Do not bump the version; versions are bumped only at release time.
7. In the PR body record what you verified live, or say that nothing was.
