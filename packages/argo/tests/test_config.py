"""``llm-rosetta argo config`` is confined to the Argo providers and models."""

from __future__ import annotations

from pathlib import Path

import pytest

from llm_rosetta_ext.argo import config, migrate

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


ROUTED = """\
{
  "config_version": 6,
  "providers": {
    "argo-chat": {
      "shim": "argo--chat_completions",
      "api_key": "me",
      "base_url": "https://apps.inside.anl.gov/argoapi/v1"
    },
    "argo-messages": {
      "shim": "argo--messages",
      "api_key": "me",
      "base_url": "https://apps.inside.anl.gov/argoapi"
    },
    "openai": {
      "type": "chat_completions",
      "api_key": "sk-test",
      "base_url": "https://api.openai.com/v1"
    }
  },
  "models": {
    "upstream": {"providers": [{"name": "argo-chat", "upstream_model": "argo-internal"}]},
    "routed": {
      "providers": [{"name": "argo-chat"}],
      "routing": {"rules": [{"use": "argo-messages"}]}
    },
    "mixed-routed": {
      "providers": [{"name": "openai"}],
      "routing": {"rules": [{"use": "argo-chat"}]}
    },
    "foreign": {"providers": [{"name": "openai"}]}
  }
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


def test_subset_counts_mixed_models(tmp_path: Path) -> None:
    path = _write(tmp_path, DEDICATED)
    document, references = migrate.load_config(path)
    view, foreign, mixed = config.subset(document, references)
    assert set(view["providers"]) == {"argo-chat"}
    assert foreign == []
    assert mixed == 0


def test_show_accounts_for_upstream_model_and_routing_targets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, ROUTED)

    assert config.main([str(path)]) == 0

    out = capsys.readouterr().out
    assert '"upstream"' in out and "argo-internal" in out
    assert '"routed"' in out and "argo-messages" in out
    assert "mixed-routed" not in out
    assert "1 other provider(s) are not shown" in out
    assert "1 model(s) mixing Argo and other providers are not shown" in out


def test_subset_reads_routing_rules_and_upstream_lanes_from_references(
    tmp_path: Path,
) -> None:
    path = _write(tmp_path, ROUTED)
    document, references = migrate.load_config(path)

    assert references["model_to_providers"]["routed"] == ["argo-chat", "argo-messages"]
    assert references["model_to_providers"]["mixed-routed"] == [
        "openai",
        "argo-chat",
    ]
    assert references["model_lanes"]["upstream"] == [
        {"provider": "argo-chat", "upstream_model": "argo-internal"}
    ]

    view, foreign, mixed = config.subset(document, references)

    assert set(view["models"]) == {"upstream", "routed"}
    assert (
        view["models"]["upstream"]["providers"][0]["upstream_model"] == "argo-internal"
    )
    assert view["models"]["routed"]["routing"]["rules"][0]["use"] == "argo-messages"
    assert foreign == ["openai"]
    assert mixed == 1


def test_subset_trusts_the_gateway_reference_graph() -> None:
    """A model entry's raw lanes are not parsed a second time here."""
    document = {
        "config_version": 6,
        "providers": {
            "argo-chat": {"shim": "argo--chat_completions"},
            "openai": {"type": "chat_completions"},
        },
        "models": {
            "routed": {"provider": "openai"},
            "plain": {"providers": [{"name": "argo-chat"}]},
        },
    }
    references = {
        "model_to_providers": {
            "routed": ["openai", "argo-chat"],
            "plain": ["argo-chat"],
        },
        "provider_to_models": {
            "openai": ["routed"],
            "argo-chat": ["routed", "plain"],
        },
        "model_lanes": {
            "routed": [{"provider": "openai", "upstream_model": None}],
            "plain": [{"provider": "argo-chat", "upstream_model": None}],
        },
        "routing_rules": {
            "routed": [{"action": "use", "provider": "argo-chat"}],
            "plain": [],
        },
    }

    view, foreign, mixed = config.subset(document, references)

    assert set(view["models"]) == {"plain"}
    assert foreign == ["openai"]
    assert mixed == 1


def test_path_defaults_to_gateway_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))

    assert config.main(["--path"]) == 2
    assert capsys.readouterr().out.strip() == str(tmp_path / "config.jsonc")


def test_show_reports_a_missing_gateway_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, DEDICATED)
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-llm-rosetta"))

    assert config.main([str(path)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert "gateway not installed" in err


def test_default_path_reports_a_missing_gateway_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-llm-rosetta"))

    assert config.main(["--path"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert "gateway not installed" in err
