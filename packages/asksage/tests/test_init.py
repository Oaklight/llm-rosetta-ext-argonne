"""``llm-rosetta asksage init``: the interactive replacement for a config."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from llm_rosetta_ext.asksage import init


def _parse(text: str) -> dict:
    """Read the rendered JSONC by dropping the comment header."""
    body = "\n".join(line for line in text.splitlines() if not line.startswith("//"))
    return json.loads(body)


def test_no_input_without_a_key_is_refused() -> None:
    args = init.build_parser().parse_args(["--no-input"])
    with pytest.raises(init.InitError):
        init.collect(args, ask=lambda prompt, default: "")


def test_no_input_uses_the_documented_defaults() -> None:
    args = init.build_parser().parse_args(
        ["--no-input", "--api-key", "k-1", "--model", "argo:gpt-4o"]
    )
    legacy = init.collect(args, ask=lambda prompt, default: "")

    assert legacy["api_keys"] == [{"key": "k-1", "weight": 1}]
    assert "host" not in legacy and "port" not in legacy
    assert legacy["asksage_server_base_url"] == "https://api.asksage.anl.gov/server"
    assert legacy["timeout_seconds"] == 30.0
    assert legacy["email"] == ""


def test_answers_fill_the_missing_flags() -> None:
    args = init.build_parser().parse_args([])
    answers = iter(["k-1", "", "12.5", "/tmp/ca.pem", "me@anl.gov"])

    def ask(prompt: str, default: str | None) -> str:
        value = next(answers, "")
        return value or (default or "")

    legacy = init.collect(args, ask=ask)

    assert legacy["api_keys"][0]["key"] == "k-1"
    assert "host" not in legacy and "port" not in legacy
    assert legacy["timeout_seconds"] == 12.5
    assert legacy["cert_path"] == "/tmp/ca.pem"
    assert legacy["email"] == "me@anl.gov"


def test_main_writes_the_document(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    destination = tmp_path / "asksage.jsonc"

    code = init.main(
        [
            "--no-input",
            "--api-key",
            "k-1",
            "--email",
            "me@anl.gov",
            "--model",
            "argo:gpt-4o",
            "--output",
            str(destination),
        ]
    )

    assert code == 0
    document = _parse(destination.read_text(encoding="utf-8"))
    assert document["config_version"] == 6
    assert "host" not in document["server"] and "port" not in document["server"]
    assert document["server"]["upstream_timeout"] == 30.0
    assert len(document["providers"]) == 1
    name, provider = next(iter(document["providers"].items()))
    assert provider["api_key"] == "k-1"
    assert provider["base_url"].endswith("/openai/v1")
    assert provider["auth_fields"]["email"] == "me@anl.gov"
    assert document["models"]["argo:gpt-4o"] == name
    assert "gateway serve" in capsys.readouterr().out


def test_main_merges_into_an_existing_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    destination = tmp_path / "config.jsonc"
    destination.write_text(
        '{"config_version": 6,'
        ' "providers": {"other": {"type": "chat_completions", "base_url": "https://api.openai.com/v1", "api_key": "sk-x"}},'
        ' "models": {"m": "other"}}',
        encoding="utf-8",
    )

    code = init.main(["--no-input", "--api-key", "k-1", "--output", str(destination)])

    assert code == 0
    document = _parse(destination.read_text(encoding="utf-8"))
    assert document["providers"]["other"]["api_key"] == "sk-x"
    assert "asksage" in document["providers"]
    assert document["models"]["m"] == "other"
    assert "(merged)" in capsys.readouterr().out


def test_force_replaces_the_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    destination = tmp_path / "config.jsonc"
    destination.write_text(
        '{"config_version": 6,'
        ' "providers": {"other": {"type": "chat_completions", "base_url": "https://api.openai.com/v1"}},'
        ' "models": {},'
        ' "server": {"host": "127.0.0.1", "port": 18765, "upstream_timeout": 9.0}}',
        encoding="utf-8",
    )

    code = init.main(
        [
            "--no-input",
            "--api-key",
            "k-1",
            "--timeout",
            "7",
            "--output",
            str(destination),
            "--force",
        ]
    )

    assert code == 0
    document = _parse(destination.read_text(encoding="utf-8"))
    assert "other" not in document["providers"]
    assert "asksage" in document["providers"]
    assert document["server"] == {"upstream_timeout": 7.0}
    assert document["config_version"] == 6
    assert "(merged)" not in capsys.readouterr().out


class _Tty:
    """A stdin that claims to be a terminal, so ``init`` prompts."""

    def isatty(self) -> bool:
        return True


def _interrupt(_prompt: str, _default: str | None) -> str:
    raise KeyboardInterrupt


def _eof(_prompt: str, _default: str | None) -> str:
    raise EOFError


def test_ctrl_c_writes_nothing_and_exits_130(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", _Tty())
    destination = tmp_path / "asksage.jsonc"
    code = init.main(["--output", str(destination)], ask=_interrupt)

    assert code == 130
    assert not destination.exists()
    assert "Cancelled; no changes written." in capsys.readouterr().err


def test_ctrl_d_writes_nothing_and_exits_130(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", _Tty())
    destination = tmp_path / "asksage.jsonc"

    assert init.main(["--output", str(destination)], ask=_eof) == 130
    assert not destination.exists()


def test_init_writes_no_models_by_default(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    destination = tmp_path / "config.jsonc"

    code = init.main(["--no-input", "--api-key", "k-1", "--output", str(destination)])

    assert code == 0
    document = _parse(destination.read_text(encoding="utf-8"))
    assert document["models"] == {}


def test_init_twice_on_its_own_output_succeeds(tmp_path: Path) -> None:
    from llm_rosetta_ext.asksage import gateway

    destination = tmp_path / "config.jsonc"
    argv = ["--no-input", "--api-key", "k-1", "--output", str(destination)]

    assert init.main(argv) == 0
    assert init.main(argv) == 0

    document = _parse(destination.read_text(encoding="utf-8"))
    assert document["config_version"] == 6
    shown = gateway.config_show(destination)
    assert shown["migration_pending"] is False
    assert shown["document"]["config_version"] == 6


def test_missing_gateway_is_a_clean_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    destination = tmp_path / "config.jsonc"
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-llm-rosetta"))

    code = init.main(["--no-input", "--api-key", "k-1", "--output", str(destination)])

    assert code == 2
    err = capsys.readouterr().err
    assert "gateway not installed" in err
    assert "Traceback" not in err
    assert not destination.exists()


def test_missing_gateway_on_the_default_path_is_a_clean_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-llm-rosetta"))

    code = init.main(["--no-input", "--api-key", "k-1"])

    assert code == 2
    err = capsys.readouterr().err
    assert err.startswith("error:")
    assert "gateway not installed" in err
    assert "Traceback" not in err


def test_merge_refuses_a_config_behind_the_current_schema(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    destination = tmp_path / "config.jsonc"
    destination.write_text('{"providers": {}, "models": {}}', encoding="utf-8")

    code = init.main(["--no-input", "--api-key", "k-1", "--output", str(destination)])

    assert code == 2
    err = capsys.readouterr().err
    assert err.startswith("error:")
    assert "Traceback" not in err
    assert destination.read_text(encoding="utf-8") == '{"providers": {}, "models": {}}'


def test_invalid_existing_config_is_a_clean_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    destination = tmp_path / "config.jsonc"
    destination.write_text("operator's file", encoding="utf-8")

    code = init.main(["--no-input", "--api-key", "k-1", "--output", str(destination)])

    assert code == 2
    err = capsys.readouterr().err
    assert "cannot read the config" in err
    assert "Traceback" not in err
    assert destination.read_text(encoding="utf-8") == "operator's file"
