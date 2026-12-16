"""``llm-rosetta argo config`` is confined to the Argo providers and models."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from llm_rosetta_ext.argo import config

SHARED = """\
// a gateway config with more than one vendor
{
  "config_version": 6,
  "providers": {
    "argo-chat": {
      "shim": "argo--chat_completions",
      "api_key": "me",
      "base_url": "https://apps.inside.anl.gov/argoapi/v1",
    },
    "argo-messages": {
      "shim": "argo--messages",
      "api_key": "me",
      "base_url": "https://apps.inside.anl.gov/argoapi",
    },
    "openai": {
      "type": "chat_completions",
      "api_key": "sk-test",
      "base_url": "https://api.openai.com/v1",
    },
  },
  "server": {"host": "0.0.0.0", "port": 44497},
  "models": {
    "only-argo": {"providers": [{"name": "argo-chat"}]},
    "mixed": {
      "providers": [{"name": "argo-chat"}, {"name": "openai"}],
    },
    "only-openai": {"provider": "openai"},
  },
}
"""

DEDICATED = """\
{
  "config_version": 6,
  "providers": {
    "argo-chat": {
      "shim": "argo--chat_completions",
      "api_key": "me",
      "base_url": "https://apps.inside.anl.gov/argoapi/v1"
    }
  },
  "models": {"m": {"providers": [{"name": "argo-chat"}]}}
}
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.jsonc"
    path.write_text(text, encoding="utf-8")
    return path


def test_show_prints_only_the_argo_part(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, SHARED)

    assert config.main([str(path), "--show"]) == 0

    out = capsys.readouterr().out
    assert "argo-chat" in out and "argo-messages" in out
    assert "only-argo" in out
    assert "sk-test" not in out, "another vendor's key is never printed"
    assert "only-openai" not in out
    assert "mixed" not in out
    assert "1 other provider(s) are not shown" in out
    assert "1 model(s) mixing Argo and other providers are not shown" in out
    assert "0.0.0.0" not in out and "44497" not in out, "the gateway owns the bind"


def test_edit_opens_the_shared_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path, SHARED)
    calls: list[list[str]] = []
    monkeypatch.setattr(config.subprocess, "call", lambda argv: calls.append(argv) or 0)

    assert config.main([str(path), "--edit"]) == 0
    assert calls and calls[0][-1] == str(path)


def test_edit_opens_a_dedicated_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path, DEDICATED)
    calls: list[list[str]] = []
    monkeypatch.setattr(config.subprocess, "call", lambda argv: calls.append(argv) or 0)

    assert config.main([str(path), "--edit"]) == 0
    assert calls and calls[0][-1] == str(path)


def test_jsonc_comments_and_trailing_commas_are_read(tmp_path: Path) -> None:
    path = _write(tmp_path, SHARED + "// trailing comment\n")
    document = config.load_document(path)
    assert set(document["providers"]) == {"argo-chat", "argo-messages", "openai"}


def test_subset_counts_mixed_models() -> None:
    document = json.loads(DEDICATED)
    view, foreign, mixed = config.subset(document)
    assert set(view["providers"]) == {"argo-chat"}
    assert foreign == []
    assert mixed == 0
