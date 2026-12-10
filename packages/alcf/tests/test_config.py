"""The ALCF config helpers: one gateway config, merged in place."""

from __future__ import annotations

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


def test_jsonc_comments_and_trailing_commas_are_read(tmp_path: Path) -> None:
    path = _write(tmp_path, EXISTING + "// trailing\n")
    document = config.load_document(path)
    assert set(document["providers"]) == {"alcf-metis", "openai"}


def test_subset_keeps_only_alcf_providers_and_models() -> None:
    # Build the document directly: the test is about the view, not the file.
    import json

    view, foreign, mixed = config.subset(json.loads(config.strip_jsonc(EXISTING)))
    assert set(view["providers"]) == {"alcf-metis"}
    assert set(view["models"]) == {"only-alcf"}
    assert foreign == ["openai"]
    assert mixed == 1
    assert view["server"] == {"data_dir": "data"}


def test_merge_preserves_other_vendors_and_the_server() -> None:
    import json

    merged, skipped = config.merge_document(
        json.loads(config.strip_jsonc(EXISTING)), INCOMING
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


def test_write_document_merges_unless_forced(tmp_path: Path) -> None:
    path = _write(tmp_path, '{"providers": {"openai": {"shim": "chat_completions"}}}')
    merged, _ = config.write_document(path, INCOMING, source="test")
    assert merged is True
    document = config.load_document(path)
    assert "openai" in document["providers"]

    merged, _ = config.write_document(path, INCOMING, source="test", force=True)
    assert merged is False
    document = config.load_document(path)
    assert "openai" not in document["providers"]
