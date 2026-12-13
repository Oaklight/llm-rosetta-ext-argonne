"""``llm-rosetta asksage migrate`` and ``config``: legacy YAML to gateway JSONC."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from llm_rosetta_ext.asksage import commands, config, migrate


def _legacy(tmp_path: Path, lines: list[str]) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _document(path: Path) -> dict:
    lines = path.read_text(encoding="utf-8").splitlines()
    body = "\n".join(line for line in lines if not line.lstrip().startswith("//"))
    return json.loads(body)


def test_migrate_writes_one_provider_per_key_and_the_extension_install(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(
        tmp_path,
        [
            "host: 127.0.0.1",
            "port: 50733",
            "timeout_seconds: 12",
            "api_keys:",
            "  - key: k-1",
            "    weight: 2",
            "    name: primary",
            "  - key: k-2",
            "    weight: 1",
        ],
    )
    (tmp_path / "available_models.json").write_text(
        json.dumps({"chat_models": {"gpt-4.1": {}, "gpt-4o": {}}}), encoding="utf-8"
    )
    out = tmp_path / "asksage.jsonc"

    assert migrate.main([str(legacy), "--output", str(out), "--no-probe"]) == 0

    document = _document(out)
    assert document["extensions"] == {
        "sources": ["argonne"],
        "install": ["argonne:asksage"],
    }
    assert set(document["providers"]) == {"asksage-primary", "asksage-2"}
    assert document["providers"]["asksage-primary"]["api_key"] == "k-1"
    assert document["providers"]["asksage-primary"]["base_url"].endswith(
        "/server/openai/v1"
    )
    assert document["server"] == {
        "host": "127.0.0.1",
        "port": 50733,
        "upstream_timeout": 12.0,
    }
    assert set(document["models"]) == {"gpt-4.1", "gpt-4o"}
    assert document["models"]["gpt-4.1"]["providers"][0] == {
        "name": "asksage-primary",
        "weight": 2,
    }
    assert oct(out.stat().st_mode & 0o777) == "0o600"
    assert "llm-rosetta gateway serve --config" in capsys.readouterr().out


def test_a_single_key_uses_the_plain_provider_name(tmp_path: Path) -> None:
    legacy = _legacy(tmp_path, ["api_key: k-1"])
    out = tmp_path / "asksage.jsonc"

    assert migrate.main([str(legacy), "--output", str(out), "--no-probe"]) == 0
    assert list(_document(out)["providers"]) == ["asksage"]


def test_migrate_reports_an_unreadable_config_without_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(tmp_path, ["api_key: k-1"])
    out = tmp_path / "config.jsonc"
    out.write_text("operator's file", encoding="utf-8")

    assert migrate.main([str(legacy), "--output", str(out), "--no-probe"]) == 2
    assert out.read_text(encoding="utf-8") == "operator's file"
    assert "cannot read" in capsys.readouterr().err

    assert (
        migrate.main([str(legacy), "--output", str(out), "--force", "--no-probe"]) == 0
    )


def test_migrate_merges_into_an_existing_config(tmp_path: Path) -> None:
    legacy = _legacy(tmp_path, ["api_key: k-1"])
    out = tmp_path / "config.jsonc"
    out.write_text(
        '{\n'
        '  "config_version": 6,\n'
        '  "providers": {"other": {"type": "chat_completions", "base_url": "https://api.openai.com/v1", "api_key": "sk-x"}},\n'
        '  "models": {"m": "other"},\n'
        '  "extensions": {"sources": ["argonne"], "install": ["argonne:argo"]},\n'
        '  "server": {"host": "127.0.0.1", "port": 18765}\n'
        '}\n',
        encoding="utf-8",
    )

    assert migrate.main([str(legacy), "--output", str(out), "--no-probe"]) == 0

    document = _document(out)
    assert document["config_version"] == 6
    assert document["providers"]["other"]["api_key"] == "sk-x"
    assert "asksage" in document["providers"]
    assert document["models"]["m"] == "other"
    assert document["server"] == {"host": "127.0.0.1", "port": 18765}
    assert document["extensions"]["install"] == ["argonne:argo", "argonne:asksage"]


def test_migrate_without_a_key_is_a_clear_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(tmp_path, ["host: 127.0.0.1"])

    assert migrate.main([str(legacy), "--output", str(tmp_path / "x.jsonc")]) == 2
    assert "no api_key" in capsys.readouterr().err


def test_migrate_print_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(tmp_path, ["api_key: k-1"])
    out = tmp_path / "asksage.jsonc"

    assert migrate.main([str(legacy), "--output", str(out), "--print"]) == 0

    assert not out.exists()
    assert '"extensions"' in capsys.readouterr().out


def test_config_locates_and_shows_the_document(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "asksage.jsonc"
    out.write_text(
        '// header\n{"providers": {"asksage": '
        '{"shim": "asksage--chat_completions"}}, "models": {}}\n',
        encoding="utf-8",
    )

    assert config.main([str(out), "--path"]) == 0
    assert str(out) in capsys.readouterr().out

    assert config.main([str(out)]) == 0
    assert "asksage" in capsys.readouterr().out


def test_config_without_a_file_points_at_migrate(tmp_path: Path) -> None:
    assert config.main([str(tmp_path / "missing.jsonc")]) == 2


def test_the_manifest_lists_the_commands_commands_exposes() -> None:
    folder = Path(__file__).resolve().parents[1]
    text = (folder / "plugin.yaml").read_text(encoding="utf-8")
    assert "migrate:" in text.split("commands:")[1]
    assert "init:" in text.split("commands:")[1]
    assert set(commands.COMMANDS) == {"init", "migrate", "config"}


def test_the_default_config_lives_at_the_root(tmp_path, monkeypatch):
    from llm_rosetta_ext.asksage.migrate import default_config_path

    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    assert default_config_path() == tmp_path / "config.jsonc"
