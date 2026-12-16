"""``llm-rosetta alcf``: init, config, login and models."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path

import pytest

from llm_rosetta_ext.alcf import commands, gateway

FOLDER = Path(__file__).resolve().parents[1]


def _parse(path: Path) -> dict:
    body = "\n".join(
        line for line in path.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("//")
    )
    return json.loads(body)


def _existing(tmp_path: Path) -> Path:
    """A gateway-valid config with one provider that belongs to another vendor."""
    path = tmp_path / "config.jsonc"
    path.write_text(
        "{\n"
        '  "config_version": 6,\n'
        '  "providers": {"openai": {"shim": "chat_completions",'
        ' "base_url": "https://api.openai.com/v1", "api_key": "sk-x"}},\n'
        '  "models": {"m": "openai"},\n'
        '  "server": {"host": "127.0.0.1", "port": 18765},\n'
        '  "extensions": {"sources": ["argonne"], "install": ["argonne:argo"]}\n'
        "}\n",
        encoding="utf-8",
    )
    return path


class _Exchange:
    """A stand-in for ``AlcfGlobus`` that never touches the network."""

    def __init__(self, *, signed_in: bool = True) -> None:
        self.signed_in = signed_in
        self.contexts = []

    def needs_interactive_setup(self, ctx) -> bool:
        return not self.signed_in

    async def credential(self, ctx) -> str:
        self.contexts.append(ctx)
        return "token"

    def login(self, ctx) -> dict:
        self.contexts.append(ctx)
        return {}

    def describe(self, ctx) -> dict:
        return {"subject": "acct-1", "expires_at": 123}


def test_the_manifest_lists_every_verb_commands_exposes() -> None:
    text = (FOLDER / "plugin.yaml").read_text(encoding="utf-8")
    commands_text = text.split("commands:")[1]
    for verb in commands.COMMANDS:
        assert f"    {verb}:" in commands_text
    assert set(commands.COMMANDS) == {"init", "config", "login", "models"}


def test_init_adds_all_clusters(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))

    assert commands.init([]) == 0

    document = _parse(tmp_path / "config.jsonc")
    assert set(document["providers"]) == {
        "alcf-metis",
        "alcf-minerva",
        "alcf-sophia",
        "alcf-tara",
    }
    assert document["extensions"] == {
        "sources": ["argonne"],
        "install": ["argonne:alcf"],
    }
    assert document["models"] == {}
    assert isinstance(document.get("config_version"), int)
    assert "wrote" in capsys.readouterr().out


def test_a_fresh_init_is_followed_by_a_merge_init(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))

    assert commands.init(["--cluster", "metis"]) == 0
    first = gateway.config_show(tmp_path / "config.jsonc")
    assert first["migration_pending"] is False
    assert isinstance(first["document"].get("config_version"), int)
    capsys.readouterr()

    assert commands.init(["--cluster", "tara"]) == 0
    second = gateway.config_show(tmp_path / "config.jsonc")
    assert second["migration_pending"] is False
    assert set(second["document"]["providers"]) == {"alcf-metis", "alcf-tara"}


def test_init_puts_one_model_on_every_named_cluster(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))

    assert commands.init(["--model", "metis:m1", "--model", "tara:m1"]) == 0

    model = _parse(tmp_path / "config.jsonc")["models"]["m1"]
    assert [lane["name"] for lane in model["providers"]] == ["alcf-metis", "alcf-tara"]


def test_init_merges_and_keeps_other_vendors(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    destination = _existing(tmp_path)

    assert commands.init(["--cluster", "metis", "--model", "metis:m2"]) == 0

    document = _parse(destination)
    assert document["providers"]["openai"]["api_key"] == "sk-x"
    assert "alcf-metis" in document["providers"]
    assert document["models"]["m"] == "openai"
    assert "m2" in document["models"]
    assert document["server"] == {"host": "127.0.0.1", "port": 18765}
    assert document["extensions"]["install"] == ["argonne:argo", "argonne:alcf"]


def test_init_keeps_a_model_owned_by_another_vendor(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    destination = _existing(tmp_path)

    assert commands.init(["--cluster", "metis", "--model", "metis:m"]) == 0

    document = _parse(destination)
    assert document["models"]["m"] == "openai"
    assert "kept model 'm'" in capsys.readouterr().err


def test_init_force_replaces_the_file(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    destination = _existing(tmp_path)

    assert commands.init(["--cluster", "metis", "--force"]) == 0

    document = _parse(destination)
    assert "openai" not in document["providers"]
    assert "alcf-metis" in document["providers"]
    shown = gateway.config_show(destination)
    assert shown["migration_pending"] is False
    assert isinstance(shown["document"].get("config_version"), int)


def test_init_force_replaces_an_unreadable_config(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    path = tmp_path / "config.jsonc"
    path.write_text("not json {", encoding="utf-8")

    assert commands.init(["--cluster", "metis", "--force"]) == 0

    assert set(_parse(path)["providers"]) == {"alcf-metis"}
    assert gateway.config_show(path)["migration_pending"] is False


def test_init_refuses_to_take_over_a_foreign_provider_name(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    path = tmp_path / "config.jsonc"
    path.write_text(
        '{\n'
        '  "config_version": 6,\n'
        '  "providers": {"alcf-metis": {"shim": "chat_completions",'
        ' "base_url": "https://api.openai.com/v1", "api_key": "sk-x"}}\n'
        '}\n',
        encoding="utf-8",
    )

    assert commands.init(["--cluster", "metis"]) == 2
    assert "another vendor" in capsys.readouterr().err
    assert _parse(path)["providers"]["alcf-metis"]["shim"] == "chat_completions"


def test_config_shows_only_the_alcf_part(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    _existing(tmp_path)
    assert commands.init(["--cluster", "metis", "--model", "metis:m2"]) == 0
    capsys.readouterr()

    assert commands.config(["--show"]) == 0
    out = capsys.readouterr().out
    assert "alcf-metis" in out
    assert "sk-x" not in out
    assert "1 other provider(s) are not shown" in out


def test_config_reports_a_show_without_references(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    path = _existing(tmp_path)
    monkeypatch.setattr(
        commands._config,
        "load_show",
        lambda p: {"document": {"providers": {}, "models": {}}},
    )

    assert commands.config([str(path)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "model_to_providers" in captured.err


def test_auth_context_reads_the_gateway_provider_state() -> None:
    show = {
        "provider_state": {
            "alcf-metis": {"auth_state_dir": "/gateway/data/shim-auth/alcf-metis"},
        }
    }
    ctx = commands._auth_context("alcf-metis", show)
    assert ctx.provider == "alcf-metis"
    assert ctx.state_dir == "/gateway/data/shim-auth/alcf-metis"
    assert commands._auth_context("alcf-tara", show).state_dir is None
    assert commands._auth_context("alcf-metis", {}).state_dir is None


def test_models_uses_provider_state_for_auth_context(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    show = {
        "document": {
            "providers": {
                "alcf-metis": {"shim": "alcf_metis--chat_completions"},
            }
        },
        "provider_state": {
            "alcf-metis": {"auth_state_dir": "/gateway/state/alcf-metis"},
        },
    }
    monkeypatch.setattr(commands, "_load_show", lambda path: show)
    seen = []

    class _Recording(_Exchange):
        def needs_interactive_setup(self, ctx) -> bool:
            seen.append(ctx)
            return True

    monkeypatch.setattr(commands, "AlcfGlobus", _Recording)

    assert commands.models(["--cluster", "metis"]) == 2
    assert [ctx.provider for ctx in seen] == ["alcf-metis"]
    assert seen[0].state_dir == "/gateway/state/alcf-metis"
    assert "alcf login" in capsys.readouterr().err


def test_init_checks_sign_in_with_gateway_provider_state(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    monkeypatch.setattr(
        commands._config,
        "load_show",
        lambda path: {
            "document": {
                "providers": {
                    "alcf-metis": {"shim": "alcf_metis--chat_completions"},
                }
            },
            "provider_state": {
                "alcf-metis": {"auth_state_dir": "/gateway/state/alcf-metis"},
            },
        },
    )
    seen = []

    class _Recording(_Exchange):
        def needs_interactive_setup(self, ctx) -> bool:
            seen.append(ctx)
            return True

    monkeypatch.setattr(commands, "AlcfGlobus", _Recording)

    assert commands.init(["--cluster", "metis"]) == 0
    assert [ctx.provider for ctx in seen] == ["alcf-metis"]
    assert seen[0].state_dir == "/gateway/state/alcf-metis"
    assert "sign in with" in capsys.readouterr().err


def test_config_edit_opens_the_shared_file(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    path = _existing(tmp_path)
    calls: list[list[str]] = []
    monkeypatch.setattr(
        commands.subprocess, "call", lambda argv: calls.append(argv) or 0
    )

    assert commands.config(["--edit"]) == 0
    assert calls and calls[0][-1] == str(path)
    assert capsys.readouterr().out == ""


def test_login_delegates_to_the_gateway(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """The gateway is the only writer of login state; login is a wrapper."""
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    _existing(tmp_path)
    assert commands.init(["--cluster", "tara"]) == 0
    seen: list[str] = []

    def fake_credential(provider, config_path=None):
        seen.append(provider)
        return {
            "ok": True,
            "provider": provider,
            "auth_state_dir": "/data/shim-auth/x",
            "access_token": "FAKE-TOP-ACCESS",
            "record": {
                "access_token": "FAKE-ACCESS",
                "refresh_token": "FAKE-REFRESH",
                "id_token": "FAKE-ID",
            },
        }

    monkeypatch.setattr(commands, "_gw_credential", fake_credential)

    assert commands.login([]) == 0

    assert seen == ["alcf-tara"]
    captured = capsys.readouterr()
    assert "alcf-tara" in captured.out
    for secret in (
        "FAKE-TOP-ACCESS",
        "FAKE-ACCESS",
        "FAKE-REFRESH",
        "FAKE-ID",
        "access_token",
        "refresh_token",
        "/data/shim-auth/x",
    ):
        assert secret not in captured.out + captured.err


def test_login_requires_a_config(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    seen: list[str] = []
    monkeypatch.setattr(
        commands,
        "_gw_credential",
        lambda provider, config_path=None: seen.append(provider) or {"ok": True},
    )

    assert commands.login([]) == 1
    assert "llm-rosetta alcf init" in capsys.readouterr().err
    assert seen == []


def test_login_defaults_to_the_first_configured_provider(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    assert commands.init(["--cluster", "metis", "--cluster", "tara"]) == 0
    capsys.readouterr()
    seen: list[str] = []
    monkeypatch.setattr(
        commands,
        "_gw_credential",
        lambda provider, config_path=None: seen.append(provider)
        or {"ok": True},
    )

    assert commands.login([]) == 0
    assert seen == ["alcf-metis"]


def test_login_reports_a_gateway_refusal(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    _existing(tmp_path)
    monkeypatch.setattr(
        commands,
        "_gw_credential",
        lambda provider, config_path=None: {
            "ok": False,
            "stderr": "Unknown provider 'alcf-metis'. Configured providers: (none)",
        },
    )

    assert commands.login([]) == 1
    assert "llm-rosetta alcf init" in capsys.readouterr().err


def test_init_and_login_report_a_missing_gateway(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-gateway"))

    assert commands.init(["--cluster", "metis"]) == 2
    assert "gateway not installed" in capsys.readouterr().err

    _existing(tmp_path)
    assert commands.login([]) == 1
    assert "gateway not installed" in capsys.readouterr().err


def test_init_reports_a_malformed_config(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    (tmp_path / "config.jsonc").write_text("not json {", encoding="utf-8")

    assert commands.init(["--cluster", "metis"]) == 2
    assert "cannot read" in capsys.readouterr().err


def test_models_filters_by_the_cluster_framework(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    assert commands.init(["--cluster", "metis"]) == 0
    capsys.readouterr()
    monkeypatch.setattr(commands, "AlcfGlobus", lambda: _Exchange())
    monkeypatch.setattr(
        commands,
        "_get_json",
        lambda url, token: [
            {"id": "api-model", "framework": "api"},
            {"id": "vllm-model", "framework": "vllm"},
            {"id": "no-framework"},
        ],
    )

    assert commands.models(["--cluster", "metis", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"metis": ["api-model"]}


def test_models_refuses_without_a_sign_in(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    monkeypatch.setattr(commands, "AlcfGlobus", lambda: _Exchange(signed_in=False))

    assert commands.models(["--cluster", "metis"]) == 2
    assert "alcf login" in capsys.readouterr().err


def test_an_http_error_carries_the_upstream_explanation(monkeypatch) -> None:
    def refuse(*_args, **_kwargs):
        raise urllib.error.HTTPError(
            "https://example.test/models",
            401,
            "Unauthorized",
            {},
            io.BytesIO(b'{"error": "high-assurance timeout"}'),
        )

    monkeypatch.setattr(commands.urllib.request, "urlopen", refuse)

    with pytest.raises(commands.CommandError) as caught:
        commands._get_json("https://example.test/models", "token")

    assert "401" in str(caught.value)
    assert "high-assurance timeout" in str(caught.value)
    assert "token" not in str(caught.value)


def test_ctrl_c_is_reported_and_exits_130(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    _existing(tmp_path)

    def _interrupted(provider, config_path=None):
        raise KeyboardInterrupt

    monkeypatch.setattr(commands, "_gw_credential", _interrupted)

    assert commands.login([]) == 130
    assert "Cancelled." in capsys.readouterr().err


def test_models_defaults_to_all_four_clusters(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    assert commands.init(["--cluster", "metis"]) == 0
    capsys.readouterr()
    monkeypatch.setattr(commands, "AlcfGlobus", lambda: _Exchange())
    monkeypatch.setattr(
        commands,
        "_get_json",
        lambda url, token: [
            {"id": url.rsplit("/", 2)[1] + "-api", "framework": "api"},
            {"id": url.rsplit("/", 2)[1] + "-vllm", "framework": "vllm"},
        ],
    )

    assert commands.models(["--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert set(result) == {"metis", "minerva", "sophia", "tara"}
    assert result["sophia"] == ["sophia-vllm"]


def test_models_keeps_listing_when_one_cluster_is_unsigned(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))

    class _PartlySignedIn(_Exchange):
        def needs_interactive_setup(self, ctx) -> bool:
            return ctx.provider == "alcf-tara"

    monkeypatch.setattr(commands, "AlcfGlobus", _PartlySignedIn)
    monkeypatch.setattr(
        commands,
        "_get_json",
        lambda url, token: [{"id": "m", "framework": "api"}],
    )

    assert commands.models(["--json"]) == 1
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert set(result) == {"metis", "minerva", "sophia"}
    assert "alcf-tara" in captured.err
