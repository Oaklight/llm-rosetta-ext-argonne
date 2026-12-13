"""``llm-rosetta argo migrate`` and ``config``: legacy YAML to gateway JSONC."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from llm_rosetta_ext.argo import config, migrate


def _legacy(tmp_path: Path, **overrides) -> Path:
    path = tmp_path / "config.yaml"
    lines = [
        "config_version: '3'",
        "user: alice",
        "host: 127.0.0.1",
        "port: 44497",
        "argo_base_url: https://apps.inside.anl.gov/argoapi",
        "default_chat_model: gpt-5.4-nano",
    ]
    for key, value in overrides.items():
        lines.append(f"{key}: {value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _document(path: Path) -> dict:
    lines = path.read_text(encoding="utf-8").splitlines()
    body = "\n".join(line for line in lines if not line.lstrip().startswith("//"))
    return json.loads(body)


def test_migrate_writes_a_gateway_config_and_prints_the_start_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(tmp_path)
    out = tmp_path / "argo.jsonc"

    assert migrate.main([str(legacy), "--output", str(out)]) == 0

    document = _document(out)
    assert document["extensions"] == {
        "sources": ["argonne"],
        "install": ["argonne:argo"],
    }
    assert set(document["providers"]) == {
        "argo-chat",
        "argo-messages",
        "argo-responses",
        "argo-embeddings",
    }
    assert (
        document["providers"]["argo-embeddings"]["embeddings_shim"]
        == "argo--embeddings"
    )
    assert document["providers"]["argo-chat"]["api_key"] == "alice"
    assert document["providers"]["argo-chat"]["base_url"].endswith("/argoapi/v1")
    assert document["providers"]["argo-responses"]["base_url"].endswith("/argoapi/v1")
    assert document["server"] == {"host": "127.0.0.1", "port": 44497}
    assert "gpt-5.4-nano" in document["models"]
    assert oct(out.stat().st_mode & 0o777) == "0o600"
    assert "llm-rosetta gateway serve --config" in capsys.readouterr().out


def test_migrate_reports_an_unreadable_config_without_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(tmp_path)
    out = tmp_path / "config.jsonc"
    out.write_text("operator's file", encoding="utf-8")

    assert migrate.main([str(legacy), "--output", str(out)]) == 2
    assert out.read_text(encoding="utf-8") == "operator's file"
    assert "cannot read" in capsys.readouterr().err

    assert migrate.main([str(legacy), "--output", str(out), "--force"]) == 0
    assert "extensions" in out.read_text(encoding="utf-8")


def test_migrate_merges_into_an_existing_config(tmp_path: Path) -> None:
    legacy = _legacy(tmp_path)
    out = tmp_path / "config.jsonc"
    out.write_text(
        '{\n'
        '  "config_version": 6,\n'
        '  "providers": {"other": {"type": "chat_completions", "base_url": "https://api.openai.com/v1", "api_key": "sk-x"}},\n'
        '  "models": {"m": "other"},\n'
        '  "extensions": {"sources": ["argonne"], "install": ["argonne:alcf"]},\n'
        '  "server": {"host": "127.0.0.1", "port": 18765}\n'
        '}\n',
        encoding="utf-8",
    )

    assert migrate.main([str(legacy), "--output", str(out)]) == 0

    document = _document(out)
    assert document["config_version"] == 6
    assert document["providers"]["other"]["api_key"] == "sk-x"
    assert "argo-chat" in document["providers"]
    assert document["models"]["m"] == "other"
    assert "gpt-5.4-nano" in document["models"]
    assert document["server"] == {"host": "127.0.0.1", "port": 18765}
    assert document["extensions"]["install"] == ["argonne:alcf", "argonne:argo"]


def test_migrate_print_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(tmp_path)
    out = tmp_path / "argo.jsonc"

    assert migrate.main([str(legacy), "--output", str(out), "--print"]) == 0

    assert not out.exists()
    assert '"extensions"' in capsys.readouterr().out


def test_migrate_without_an_account_is_a_clear_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(tmp_path)
    legacy.write_text("config_version: '3'\n", encoding="utf-8")

    assert migrate.main([str(legacy), "--output", str(tmp_path / "x.jsonc")]) == 2
    assert "no 'user'" in capsys.readouterr().err


def test_config_locates_and_shows_the_document(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "argo.jsonc"
    out.write_text(
        '// header\n{"providers": {"argo-chat": '
        '{"shim": "argo--chat_completions"}}, "models": {}}\n',
        encoding="utf-8",
    )

    assert config.main([str(out), "--path"]) == 0
    assert str(out) in capsys.readouterr().out

    assert config.main([str(out)]) == 0
    assert "argo-chat" in capsys.readouterr().out


def test_config_without_a_file_points_at_migrate(tmp_path: Path) -> None:
    assert config.main([str(tmp_path / "missing.jsonc")]) == 2


def test_the_default_config_lives_at_the_root(tmp_path, monkeypatch):
    from llm_rosetta_ext.argo.migrate import default_config_path

    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    assert default_config_path() == tmp_path / "config.jsonc"
