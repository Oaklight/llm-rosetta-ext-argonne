"""``llm-rosetta asksage config`` is confined to its own providers and models."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from llm_rosetta_ext.asksage import config, gateway, migrate

SHARED = """\
// a gateway config with more than one vendor
{
  "config_version": 6,
  "providers": {
    "asksage": {
      "shim": "asksage--chat_completions",
      "base_url": "https://api.asksage.anl.gov/server/openai/v1",
      "api_key": "k-test"
    },
    "openai": {
      "shim": "chat_completions",
      "base_url": "https://api.openai.com/v1",
      "api_key": "sk-test"
    },
  },
  "server": {"host": "0.0.0.0", "port": 50733, "upstream_timeout": 30.0},
  "models": {
    "only-asksage": "asksage",
    "mixed": {"providers": [{"name": "asksage"}, {"name": "openai"}]},
    "only-openai": {"provider": "openai"},
  },
}
"""

ROUTED = """\
{
  "config_version": 6,
  "providers": {
    "asksage": {
      "shim": "asksage--chat_completions",
      "base_url": "https://api.asksage.anl.gov/server/openai/v1",
      "api_key": "k-test"
    },
    "openai": {
      "shim": "chat_completions",
      "base_url": "https://api.openai.com/v1",
      "api_key": "sk-test"
    }
  },
  "models": {
    "only-asksage": "asksage",
    "owned-lane": {
      "providers": [{"name": "asksage", "upstream_model": "up-a"}]
    },
    "routed-owned": {"routing": {"rules": [{"use": "asksage"}]}},
    "mixed": {
      "providers": [{"name": "asksage"}, {"name": "openai"}]
    },
    "mixed-lane": {
      "providers": [
        {"name": "asksage", "upstream_model": "up-a"},
        {"name": "openai", "upstream_model": "up-b"}
      ]
    },
    "bare-mixed": {"providers": ["asksage", "openai"]},
    "routed-mixed": {
      "routing": {"rules": [{"use": "asksage"}, {"use": "openai"}]}
    },
    "paused-foreign": {
      "providers": [{"name": "asksage"}],
      "routing": {"rules": [{"pause": "openai"}]}
    },
    "only-openai": {"provider": "openai"}
  }
}
"""

DEDICATED = """\
{
  "config_version": 6,
  "providers": {
    "asksage": {
      "shim": "asksage--chat_completions",
      "base_url": "https://api.asksage.anl.gov/server/openai/v1"
    }
  },
  "models": {"m": "asksage"}
}
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.jsonc"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "shim", ["asksage--chat_completions", "asksage_query--chat_completions"]
)
def test_show_prints_only_the_asksage_part(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], shim: str
) -> None:
    path = _write(tmp_path, SHARED.replace("asksage--chat_completions", shim))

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


def test_show_uses_gateway_references_for_lanes_and_routing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, ROUTED)

    assert config.main([str(path), "--show"]) == 0

    out = capsys.readouterr().out
    assert "only-asksage" in out
    assert "owned-lane" in out and "up-a" in out, "an owned lane stays visible"
    assert "routed-owned" in out, "a model owned through routing.rules stays visible"
    for hidden in (
        "mixed-lane",
        "bare-mixed",
        "routed-mixed",
        "paused-foreign",
        "only-openai",
    ):
        assert hidden not in out
    assert "// asksage view: 1 provider(s), 3 model(s)" in out
    assert "// 1 other provider(s) are not shown" in out
    assert "// 5 model(s) mixing AskSage and other providers are not shown" in out


def test_subset_uses_the_gateway_references_block(tmp_path: Path) -> None:
    shown = gateway.config_show(_write(tmp_path, ROUTED))
    view, foreign, mixed = config.subset(shown["document"], shown["references"])
    assert set(view["providers"]) == {"asksage"}
    assert set(view["models"]) == {"only-asksage", "owned-lane", "routed-owned"}
    assert view["models"]["owned-lane"]["providers"][0]["upstream_model"] == "up-a"
    assert foreign == ["openai"]
    assert mixed == 5


def test_subset_accepts_the_full_show_payload(tmp_path: Path) -> None:
    shown = gateway.config_show(_write(tmp_path, ROUTED))
    view, foreign, mixed = config.subset(shown)
    assert set(view["models"]) == {"only-asksage", "owned-lane", "routed-owned"}
    assert foreign == ["openai"]
    assert mixed == 5


def test_subset_requires_gateway_references() -> None:
    document = json.loads(DEDICATED)
    with pytest.raises(ValueError, match="references"):
        config.subset(document)


def test_subset_reads_model_lanes_and_routing_rules_without_the_merged_map() -> None:
    document = json.loads(ROUTED)
    references = {
        "model_lanes": {
            "only-asksage": [{"provider": "asksage", "upstream_model": None}],
            "owned-lane": [{"provider": "asksage", "upstream_model": "up-a"}],
            "mixed-lane": [
                {"provider": "asksage", "upstream_model": "up-a"},
                {"provider": "openai", "upstream_model": "up-b"},
            ],
            "only-openai": [{"provider": "openai", "upstream_model": None}],
        },
        "routing_rules": {
            "routed-owned": [{"action": "use", "provider": "asksage"}],
            "mixed-lane": [{"action": "use", "provider": "openai"}],
        },
    }

    view, foreign, mixed = config.subset(document, references)

    assert set(view["models"]) == {"only-asksage", "owned-lane", "routed-owned"}
    assert foreign == ["openai"]
    assert mixed == 1


def test_subset_reads_provider_to_models_without_the_merged_map() -> None:
    document = json.loads(ROUTED)
    references = {
        "provider_to_models": {
            "asksage": ["only-asksage", "mixed"],
            "openai": ["mixed", "only-openai"],
        }
    }

    view, foreign, mixed = config.subset(document, references)

    assert set(view["models"]) == {"only-asksage"}
    assert foreign == ["openai"]
    assert mixed == 1


def test_show_reports_a_gateway_without_references(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, DEDICATED)
    monkeypatch.setattr(
        migrate,
        "_gw_show",
        lambda _path: {"document": json.loads(DEDICATED)},
    )

    assert config.main([str(path), "--show"]) == 2

    err = capsys.readouterr().err
    assert "no config references" in err
    assert "0.14.1.dev3" in err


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


def test_jsonc_comments_are_read(tmp_path: Path) -> None:
    path = _write(tmp_path, SHARED + "// trailing comment\n")
    document = config.load_document(path)
    assert set(document["providers"]) == {"asksage", "openai"}


def test_subset_counts_mixed_models(tmp_path: Path) -> None:
    shown = gateway.config_show(_write(tmp_path, DEDICATED))
    view, foreign, mixed = config.subset(shown["document"], shown["references"])
    assert set(view["providers"]) == {"asksage"}
    assert foreign == []
    assert mixed == 0


def test_the_fixtures_are_current_gateway_configs(tmp_path: Path) -> None:
    for text in (SHARED, DEDICATED):
        path = _write(tmp_path, text)
        shown = gateway.config_show(path)
        assert shown["migration_pending"] is False
        assert shown["document"]["config_version"] == 6
        assert set(shown["references"]) == {
            "model_to_providers",
            "provider_to_models",
            "model_lanes",
            "routing_rules",
        }


def test_unreadable_config_surfaces_the_gateways_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, "operator's file")

    assert config.main([str(path), "--show"]) == 2

    err = capsys.readouterr().err
    assert err.startswith("error:")
    assert "cannot read the config" in err
    assert "as JSONC" not in err


def test_missing_gateway_default_path_is_a_clean_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-llm-rosetta"))

    assert config.main(["--path"]) == 2

    err = capsys.readouterr().err
    assert err.startswith("error:")
    assert "gateway not installed" in err
    assert "Traceback" not in err


def test_missing_gateway_on_an_explicit_config_is_a_clean_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, DEDICATED)
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-llm-rosetta"))

    assert config.main([str(path), "--show"]) == 2

    err = capsys.readouterr().err
    assert err.startswith("error:")
    assert "gateway not installed" in err
    assert "Traceback" not in err


def test_config_default_path_follows_gateway_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    path = _write(tmp_path, DEDICATED)

    assert config.main(["--path"]) == 0

    assert capsys.readouterr().out.strip() == str(path)


def test_production_modules_import_only_stdlib_and_contracts() -> None:
    import ast
    import sys

    root = Path(__file__).resolve().parents[1]
    for path in sorted(root.rglob("*.py")):
        if "tests" in path.relative_to(root).parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    continue
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                top = module.split(".")[0]
                assert top in sys.stdlib_module_names or module.startswith(
                    "llm_rosetta.contracts"
                ), f"{path} imports {module}"
