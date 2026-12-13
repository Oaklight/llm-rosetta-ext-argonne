"""The ALCF config helpers: one gateway config, merged in place."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from llm_rosetta_ext.alcf import config


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.jsonc"
    path.write_text(text, encoding="utf-8")
    return path


EXISTING = """\
// a gateway config with more than one vendor
{
  "config_version": 6,
  "providers": {
    "alcf-metis": {"shim": "alcf_metis--chat_completions"},
    "openai": {"shim": "chat_completions", "api_key": "sk-test"},
  },
  "models": {
    "only-alcf": {"providers": [{"name": "alcf-metis"}]},
    "only-openai": "openai",
    "mixed": {"providers": [{"name": "alcf-metis"}, {"name": "openai"}]},
  },
  "server": {"host": "127.0.0.1", "port": 18765, "data_dir": "data"},
  "extensions": {"sources": ["argonne"], "install": ["argonne:argo"]},
}
"""

def _jsonc(text: str) -> dict:
    """Parse the test's own JSONC fixture (trailing commas and comments)."""
    import re

    body = "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("//")
    )
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", body))


_EXISTING = _jsonc(EXISTING)

INCOMING = {
    "providers": {"alcf-tara": {"shim": "alcf_tara--chat_completions"}},
    "models": {
        "new": {"providers": [{"name": "alcf-tara"}]},
        "only-openai": {"providers": [{"name": "alcf-tara"}]},
    },
    "extensions": {"sources": ["argonne"], "install": ["argonne:alcf"]},
    "config_version": 1,
}


def test_the_default_config_lives_at_the_root(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    assert config.default_config_path() == tmp_path / "config.jsonc"


def test_the_gateway_is_the_only_reader(monkeypatch, tmp_path: Path) -> None:
    """load_document asks the gateway; it never parses the file itself."""
    seen: dict[str, object] = {}

    def fake_show(path, **_kw):
        seen["path"] = path
        return {"document": _EXISTING}

    monkeypatch.setattr(config, "_gw_show", fake_show)
    document = config.load_document(tmp_path / "config.jsonc")
    assert seen["path"] == tmp_path / "config.jsonc"
    assert set(document["providers"]) == {"alcf-metis", "openai"}


def test_subset_keeps_only_alcf_providers_and_models() -> None:
    # Build the document directly: the test is about the view, not the file.
    import json

    view, foreign, mixed = config.subset(_EXISTING)
    assert set(view["providers"]) == {"alcf-metis"}
    assert set(view["models"]) == {"only-alcf"}
    assert foreign == ["openai"]
    assert mixed == 1
    assert view["server"] == {"data_dir": "data"}


def test_merge_preserves_other_vendors_and_the_server() -> None:
    import json

    merged, skipped = config.merge_document(
        _EXISTING, INCOMING
    )

    assert set(merged["providers"]) == {"alcf-metis", "openai", "alcf-tara"}
    assert merged["server"]["port"] == 18765
    assert merged["config_version"] == 6
    assert merged["extensions"]["install"] == ["argonne:argo", "argonne:alcf"]
    assert "new" in merged["models"]
    assert merged["models"]["only-openai"] == "openai"
    assert skipped == ["only-openai"]


def test_a_provider_name_owned_by_another_vendor_is_refused() -> None:
    existing = {"providers": {"alcf-metis": {"shim": "chat_completions"}}}
    incoming = {"providers": {"alcf-metis": {"shim": "alcf_metis--chat_completions"}}}
    with pytest.raises(config.ConfigError):
        config.merge_document(existing, incoming)


def test_write_document_sends_a_patch_to_the_gateway(monkeypatch, tmp_path: Path) -> None:
    """The extension never writes the file: it hands a patch to the gateway."""
    path = _write(tmp_path, EXISTING)
    patches: list[dict] = []

    monkeypatch.setattr(config, "_gw_show", lambda p, **_kw: {"document": _EXISTING})
    monkeypatch.setattr(config, "_gw_apply", lambda patch, p, **_kw: patches.append(patch) or {"ok": True})

    merged, skipped = config.write_document(path, INCOMING, source="test")
    assert merged is True
    assert skipped == ["only-openai"]
    assert patches[0]["providers"]["alcf-tara"]["shim"] == "alcf_tara--chat_completions"
    # Another vendor's entry survives: the patch simply does not name it.
    assert "openai" not in patches[0]["providers"]


def test_a_forced_replace_asks_the_gateway_to_replace(monkeypatch, tmp_path: Path) -> None:
    path = _write(tmp_path, EXISTING)
    calls: list[dict] = []

    def fake_apply(patch, p, **kw):
        calls.append({"patch": patch, **kw})
        return {"ok": True}

    monkeypatch.setattr(config, "_gw_apply", fake_apply)

    merged, _ = config.write_document(path, INCOMING, source="test", force=True)
    assert merged is False
    assert calls[0]["replace"] is True
    # The patch names only this extension's entries; --replace drops the rest.
    assert "openai" not in calls[0]["patch"]["providers"]


def test_a_gateway_refusal_becomes_a_config_error(monkeypatch, tmp_path: Path) -> None:
    path = _write(tmp_path, EXISTING)
    monkeypatch.setattr(config, "_gw_show", lambda p, **_kw: {"document": _EXISTING})
    monkeypatch.setattr(
        config,
        "_gw_apply",
        lambda patch, p, **_kw: {"ok": False, "errors": ["provider 'x': unknown shim"]},
    )
    with pytest.raises(config.ConfigError, match="unknown shim"):
        config.write_document(path, INCOMING, source="test")
