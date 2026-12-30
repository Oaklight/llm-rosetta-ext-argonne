"""``llm-rosetta asksage migrate`` and ``config``: legacy YAML to gateway JSONC."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path

import pytest

from llm_rosetta_ext.asksage import commands, config, gateway, migrate


def _legacy(tmp_path: Path, lines: list[str]) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _document(path: Path) -> dict:
    lines = path.read_text(encoding="utf-8").splitlines()
    body = "\n".join(line for line in lines if not line.lstrip().startswith("//"))
    return json.loads(body)


@pytest.mark.parametrize("ids", [[], ["fixture-model"]])
def test_discovery_accepts_a_valid_model_list(tmp_path, monkeypatch, ids):
    legacy = _legacy(tmp_path, ["api_key: fixture-key"])
    out = tmp_path / "config.jsonc"
    payload = json.dumps({"data": [{"id": model} for model in ids]}).encode()
    monkeypatch.setattr(
        migrate.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(payload)
    )

    assert migrate.main([str(legacy), "--output", str(out)]) == 0
    assert _document(out)["models"] == {model: "asksage" for model in ids}


@pytest.mark.parametrize(
    "response",
    [
        urllib.error.HTTPError("fixture-url", 401, "fixture-reason", {}, None),
        urllib.error.URLError("fixture-reason"),
        b"fixture-body",
        b'{"error":"fixture-body"}',
        b'{"data":[{"id":null}]}',
    ],
)
def test_failed_discovery_preserves_config_and_redacts_details(
    tmp_path, monkeypatch, capsys, response
):
    legacy = _legacy(
        tmp_path,
        ["api_key: fixture-key", "asksage_server_base_url: https://fixture-url.invalid"],
    )
    out = tmp_path / "config.jsonc"
    out.write_text("existing config", encoding="utf-8")

    def open_fixture(request, *, timeout):
        if isinstance(response, Exception):
            raise response
        return io.BytesIO(response)

    monkeypatch.setattr(migrate.urllib.request, "urlopen", open_fixture)
    assert migrate.main([str(legacy), "--output", str(out), "--force"]) == 2
    assert out.read_text(encoding="utf-8") == "existing config"
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "model discovery" in captured.err and "--no-probe" in captured.err
    assert "fixture-" not in captured.err
    if isinstance(response, urllib.error.HTTPError):
        assert "HTTP 401" in captured.err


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
    assert document["config_version"] == 6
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


def test_deployment_routes_keep_keys_weights_and_tenant(tmp_path: Path) -> None:
    base = "https://tenant.example:8443/custom/server"
    legacy = {
        "asksage_server_base_url": base + "/",
        "api_keys": [
            {"name": "primary", "key": "one", "weight": 7},
            {"name": "primary-open_responses", "key": "two", "weight": 2},
        ],
        "email": "operator@example.test",
    }
    expected = {
        "gpt-6.2-astra": ("open_responses", "/openai/v1"),
        "aws-bedrock-gemma-4-26b-a4b-gov": ("open_responses", "/openai/v1"),
        "google-gemini-4-argon": ("google_generate", "/google/v1beta"),
        "aws-bedrock-claude-45-sonnet-gov": ("messages", "/anthropic"),
        "google-claude-48-opus": ("chat_completions", "/openai/v1"),
        "aws-bedrock-gpt-oss-20b-gov": ("chat_completions", "/openai/v1"),
        "aws-bedrock-grok-4-7-gov": ("chat_completions", "/openai/v1"),
        "aws-bedrock-nova-lite-gov": ("chat_completions", "/openai/v1"),
        "aws-bedrock-gemma-other": ("chat_completions", "/openai/v1"),
        "google-gemini-new": ("chat_completions", "/openai/v1"),
        "gpt-6-new": ("chat_completions", "/openai/v1"),
    }
    out = tmp_path / "config.jsonc"
    migrate.write_document(out, migrate.build_document(legacy, iter(expected)))
    document = _document(out)
    assert len(document["providers"]) == 8
    for model, (lane, path) in expected.items():
        routes = document["models"][model]["providers"]
        assert [route["weight"] for route in routes] == [7, 2]
        for route, key in zip(routes, ["one", "two"]):
            provider = document["providers"][route["name"]]
            assert provider["api_key"] == key
            assert provider["auth_fields"] == {"email": legacy["email"]}
            assert provider["shim"] == f"asksage--{lane}"
            assert provider["base_url"] == base + path
            if lane == "google_generate":
                assert provider["models_path"] == base + "/get-models?format=full"


def test_migrate_reports_an_unreadable_config_without_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(tmp_path, ["api_key: k-1"])
    out = tmp_path / "config.jsonc"
    out.write_text("operator's file", encoding="utf-8")

    assert migrate.main([str(legacy), "--output", str(out), "--no-probe"]) == 2
    assert out.read_text(encoding="utf-8") == "operator's file"
    err = capsys.readouterr().err
    assert "cannot read the config" in err
    assert '"code": "unreadable"' not in err

    assert (
        migrate.main([str(legacy), "--output", str(out), "--force", "--no-probe"]) == 0
    )
    assert capsys.readouterr().err == "", "a forced replace prints no stray error"


def test_migrate_merges_into_an_existing_config(tmp_path: Path) -> None:
    legacy = _legacy(tmp_path, ["api_key: k-1"])
    out = tmp_path / "config.jsonc"
    out.write_text(
        "{\n"
        '  "config_version": 6,\n'
        '  "providers": {"other": {"type": "chat_completions", "base_url": "https://api.openai.com/v1", "api_key": "sk-x"}},\n'
        '  "models": {"m": "other"},\n'
        '  "extensions": {"sources": ["argonne"], "install": ["argonne:argo"]},\n'
        '  "server": {"host": "127.0.0.1", "port": 18765}\n'
        "}\n",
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

    assert (
        migrate.main([str(legacy), "--output", str(out), "--print", "--no-probe"]) == 0
    )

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


def test_the_default_config_comes_from_gateway_paths(tmp_path, monkeypatch):
    from llm_rosetta_ext.asksage.migrate import default_config_path

    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    assert default_config_path() == tmp_path / "config.jsonc"


def test_gateway_paths_reports_the_config_and_root(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))

    layout = gateway.paths()

    assert layout["paths"]["config"] == str(tmp_path / "config.jsonc")
    assert layout["paths"]["root"] == str(tmp_path)


def test_missing_gateway_on_the_default_config_path_is_a_clean_error(
    tmp_path, monkeypatch, capsys
):
    legacy = _legacy(tmp_path, ["api_key: k-1"])
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-llm-rosetta"))

    assert migrate.main([str(legacy), "--no-probe"]) == 2

    err = capsys.readouterr().err
    assert err.startswith("error:")
    assert "gateway not installed" in err
    assert "Traceback" not in err


def test_print_does_not_need_the_gateway(tmp_path, monkeypatch, capsys):
    legacy = _legacy(tmp_path, ["api_key: k-1"])
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-llm-rosetta"))

    assert migrate.main([str(legacy), "--print", "--no-probe"]) == 0

    assert '"extensions"' in capsys.readouterr().out


def test_migrate_twice_on_its_own_output_succeeds(tmp_path: Path) -> None:
    legacy = _legacy(tmp_path, ["host: 127.0.0.1", "port: 50733", "api_key: k-1"])
    out = tmp_path / "config.jsonc"

    assert migrate.main([str(legacy), "--output", str(out), "--no-probe"]) == 0
    assert migrate.main([str(legacy), "--output", str(out), "--no-probe"]) == 0

    document = _document(out)
    assert document["config_version"] == 6
    shown = gateway.config_show(out)
    assert shown["migration_pending"] is False
    assert shown["document"]["config_version"] == 6


def test_force_replace_uses_the_mapped_server(tmp_path: Path) -> None:
    legacy = _legacy(
        tmp_path,
        [
            "host: 0.0.0.0",
            "port: 52000",
            "timeout_seconds: 45",
            "api_key: k-1",
        ],
    )
    out = tmp_path / "config.jsonc"
    out.write_text(
        json.dumps(
            {
                "config_version": 6,
                "providers": {
                    "other": {
                        "shim": "chat_completions",
                        "base_url": "https://api.openai.com/v1",
                    }
                },
                "models": {},
                "server": {
                    "host": "127.0.0.1",
                    "port": 18765,
                    "upstream_timeout": 9.0,
                },
            }
        ),
        encoding="utf-8",
    )

    assert (
        migrate.main([str(legacy), "--output", str(out), "--force", "--no-probe"]) == 0
    )

    document = _document(out)
    assert document["server"] == {
        "host": "0.0.0.0",
        "port": 52000,
        "upstream_timeout": 45.0,
    }
    assert "other" not in document["providers"]
    assert document["config_version"] == 6


def test_merge_refuses_a_config_behind_the_current_schema(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(tmp_path, ["api_key: k-1"])
    out = tmp_path / "config.jsonc"
    out.write_text('{"providers": {}, "models": {}}', encoding="utf-8")

    assert migrate.main([str(legacy), "--output", str(out), "--no-probe"]) == 2

    err = capsys.readouterr().err
    assert err.startswith("error:")
    assert "Traceback" not in err
    assert out.read_text(encoding="utf-8") == '{"providers": {}, "models": {}}'


def test_missing_gateway_is_a_clean_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(tmp_path, ["api_key: k-1"])
    out = tmp_path / "config.jsonc"
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-llm-rosetta"))

    assert migrate.main([str(legacy), "--output", str(out), "--no-probe"]) == 2

    err = capsys.readouterr().err
    assert "gateway not installed" in err
    assert "Traceback" not in err
    assert not out.exists()


def test_missing_gateway_on_merge_is_a_clean_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(tmp_path, ["api_key: k-1"])
    out = tmp_path / "config.jsonc"
    out.write_text(
        '{"config_version": 6, "providers": {}, "models": {}}', encoding="utf-8"
    )
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-llm-rosetta"))

    assert migrate.main([str(legacy), "--output", str(out), "--no-probe"]) == 2

    err = capsys.readouterr().err
    assert "gateway not installed" in err
    assert "Traceback" not in err


def test_gateway_validation_error_is_a_clean_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _legacy(tmp_path, ["port: 70000", "api_key: k-1"])
    out = tmp_path / "config.jsonc"

    assert migrate.main([str(legacy), "--output", str(out), "--no-probe"]) == 2

    err = capsys.readouterr().err
    assert "server.port must be between 1 and 65535" in err
    assert "Traceback" not in err
