"""``llm-rosetta argo migrate`` and ``config``: legacy YAML to gateway JSONC."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from llm_rosetta_ext.argo import config, gateway, migrate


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
    assert document["providers"]["argo-embeddings"]["embeddings"] == {
        "shim": "argo--embeddings"
    }
    assert document["config_version"] == migrate.CONFIG_VERSION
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
    err = capsys.readouterr().err
    assert "cannot read" in err
    assert "Expecting value" in err

    assert migrate.main([str(legacy), "--output", str(out), "--force"]) == 0
    document = _document(out)
    assert document["config_version"] == migrate.CONFIG_VERSION
    assert "extensions" in document
    assert gateway.config_show(out)["migration_pending"] is False
    assert "Expecting value" not in capsys.readouterr().err


def test_migrate_merges_into_an_existing_config(tmp_path: Path) -> None:
    legacy = _legacy(tmp_path)
    out = tmp_path / "config.jsonc"
    out.write_text(
        "{\n"
        '  "config_version": 6,\n'
        '  "providers": {"other": {"type": "chat_completions", "base_url": "https://api.openai.com/v1", "api_key": "sk-x"}},\n'
        '  "models": {"m": "other"},\n'
        '  "extensions": {"sources": ["argonne"], "install": ["argonne:alcf"]},\n'
        '  "server": {"host": "127.0.0.1", "port": 18765}\n'
        "}\n",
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


def test_migrate_runs_twice_on_its_own_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(tmp_path)
    out = tmp_path / "argo.jsonc"

    assert migrate.main([str(legacy), "--output", str(out)]) == 0
    assert migrate.main([str(legacy), "--output", str(out)]) == 0
    assert "(merged)" in capsys.readouterr().out

    state = gateway.config_show(out)
    assert state["migration_pending"] is False
    assert state["document"]["config_version"] == migrate.CONFIG_VERSION
    assert state["document"]["providers"]["argo-embeddings"]["embeddings"] == {
        "shim": "argo--embeddings"
    }


def test_migrate_force_writes_the_legacy_server_section(tmp_path: Path) -> None:
    legacy = _legacy(tmp_path)
    out = tmp_path / "config.jsonc"
    out.write_text(
        json.dumps(
            {
                "config_version": migrate.CONFIG_VERSION,
                "providers": {
                    "other": {
                        "type": "chat_completions",
                        "base_url": "https://api.openai.com/v1",
                        "api_key": "sk-x",
                    }
                },
                "models": {},
                "server": {"host": "0.0.0.0", "port": 18765},
            }
        ),
        encoding="utf-8",
    )

    assert migrate.main([str(legacy), "--output", str(out), "--force"]) == 0

    document = _document(out)
    assert document["server"] == {"host": "127.0.0.1", "port": 44497}
    assert "other" not in document["providers"]


def test_migrate_reports_a_missing_gateway_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-llm-rosetta"))
    legacy = _legacy(tmp_path)
    out = tmp_path / "argo.jsonc"

    assert migrate.main([str(legacy), "--output", str(out)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert "gateway not installed" in err
    assert not out.exists()


def test_migrate_refuses_a_config_pending_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LC_ALL", "C")
    legacy = _legacy(tmp_path)
    out = tmp_path / "config.jsonc"
    original = json.dumps({"config_version": 1, "providers": {}, "models": {}})
    out.write_text(original, encoding="utf-8")

    assert migrate.main([str(legacy), "--output", str(out)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert "behind the current config structure" in err
    assert out.read_text(encoding="utf-8") == original


def test_migrate_reports_gateway_validation_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = tmp_path / "config.yaml"
    legacy.write_text(
        "config_version: '3'\nuser: alice\nargo_base_url: not-a-url\n",
        encoding="utf-8",
    )
    out = tmp_path / "argo.jsonc"

    assert migrate.main([str(legacy), "--output", str(out)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert "base_url must start with http" in err
    assert not out.exists()


def test_migrate_reports_a_gateway_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(tmp_path)
    out = tmp_path / "argo.jsonc"
    monkeypatch.setattr(
        migrate,
        "_gw_apply",
        lambda patch, path, replace=False: {
            "ok": False,
            "error": "the config changed on disk since it was read",
            "code": "conflict",
        },
    )

    assert migrate.main([str(legacy), "--output", str(out)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert "changed on disk" in err


def test_migrate_print_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(tmp_path)
    out = tmp_path / "argo.jsonc"

    assert migrate.main([str(legacy), "--output", str(out), "--print"]) == 0

    assert not out.exists()
    out_text = capsys.readouterr().out
    assert '"config_version": 6' in out_text
    assert '"extensions"' in out_text
    assert '"embeddings": {' in out_text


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


def test_default_config_path_uses_gateway_paths(tmp_path, monkeypatch):
    config_path = tmp_path / "from-gateway.jsonc"
    monkeypatch.setattr(
        migrate,
        "_gw_paths",
        lambda: {
            "paths": {
                "root": str(tmp_path),
                "config": str(config_path),
            }
        },
    )

    assert migrate.default_config_path() == config_path


def test_default_config_path_falls_back_to_root_when_config_missing(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        migrate, "_gw_paths", lambda: {"paths": {"root": str(tmp_path)}}
    )

    assert migrate.default_config_path() == tmp_path / "config.jsonc"


def test_default_config_path_rejects_missing_gateway_paths(monkeypatch):
    monkeypatch.setattr(migrate, "_gw_paths", lambda: {"paths": {}})

    with pytest.raises(migrate.MigrationError, match="no paths.config or paths.root"):
        migrate.default_config_path()


def test_default_config_path_reports_a_missing_gateway(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-llm-rosetta"))

    with pytest.raises(migrate.MigrationError, match="gateway not installed"):
        migrate.default_config_path()

    legacy = _legacy(tmp_path)
    assert migrate.main([str(legacy)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert "gateway not installed" in err
    assert not (tmp_path / "config.jsonc").exists()


def test_migrate_writes_to_the_gateway_default_path(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(home))
    legacy = _legacy(tmp_path)

    assert migrate.main([str(legacy)]) == 0

    out = home / "config.jsonc"
    assert out.is_file()
    printed = capsys.readouterr().out
    assert f"wrote {out}" in printed
    assert "llm-rosetta-gateway" in printed


def test_migrate_print_needs_no_gateway(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-llm-rosetta"))
    legacy = _legacy(tmp_path)

    assert migrate.main([str(legacy), "--print"]) == 0

    out_text = capsys.readouterr().out
    assert '"config_version": 6' in out_text
    assert not (tmp_path / "config.jsonc").exists()
