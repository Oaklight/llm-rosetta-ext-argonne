"""``llm-rosetta asksage config`` is confined to its own providers and models."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from llm_rosetta_ext.asksage import config

SHARED = """\
// a gateway config with more than one vendor
{
  "config_version": 1,
  "providers": {
    "asksage": {"shim": "asksage--chat_completions", "api_key": "k-test"},
    "openai": {"shim": "chat_completions", "api_key": "sk-test"},
  },
  "server": {"host": "0.0.0.0", "port": 50733, "upstream_timeout": 30.0},
  "models": {
    "only-asksage": "asksage",
    "mixed": {"providers": [{"name": "asksage"}, {"name": "openai"}]},
    "only-openai": {"provider": "openai"},
  },
}
"""

DEDICATED = """\
{
  "config_version": 1,
  "providers": {"asksage": {"shim": "asksage--chat_completions"}},
  "models": {"m": "asksage"}
}
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.jsonc"
    path.write_text(text, encoding="utf-8")
    return path


def test_show_prints_only_the_asksage_part(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, SHARED)

    assert config.main([str(path), "--show"]) == 0

    out = capsys.readouterr().out
    assert "asksage" in out
    assert "only-asksage" in out
    assert "sk-test" not in out, "another vendor's key is never printed"
    assert "only-openai" not in out
    assert "mixed" not in out
    assert "1 other provider(s) are not shown" in out
    assert "1 model(s) mixing AskSage and other providers are not shown" in out
    assert "0.0.0.0" not in out and "50733" not in out, "the gateway owns the bind"
    assert "upstream_timeout" in out, "the lane timeout is ours to show"


def test_edit_refuses_a_shared_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, SHARED)
    calls: list[list[str]] = []
    monkeypatch.setattr(config.subprocess, "call", lambda argv: calls.append(argv) or 0)

    assert config.main([str(path), "--edit"]) == 2

    assert calls == [], "no editor is opened for a shared file"
    assert "refusing to edit" in capsys.readouterr().out


def test_edit_opens_a_dedicated_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path, DEDICATED)
    calls: list[list[str]] = []
    monkeypatch.setattr(config.subprocess, "call", lambda argv: calls.append(argv) or 0)

    assert config.main([str(path), "--edit"]) == 0
    assert calls and calls[0][-1] == str(path)


def test_jsonc_comments_are_read(tmp_path: Path) -> None:
    path = _write(tmp_path, SHARED + "// trailing comment\n")
    document = config.load_document(path)
    assert set(document["providers"]) == {"asksage", "openai"}


def test_subset_counts_mixed_models() -> None:
    document = json.loads(DEDICATED)
    view, foreign, mixed = config.subset(document)
    assert set(view["providers"]) == {"asksage"}
    assert foreign == []
    assert mixed == 0
