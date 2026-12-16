"""``llm-rosetta argo init``: the interactive replacement for `config init`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from llm_rosetta_ext.argo import gateway, init


def _parse(text: str) -> dict:
    """Read the rendered JSONC by dropping the comment header."""
    body = "\n".join(line for line in text.splitlines() if not line.startswith("//"))
    return json.loads(body)


def test_no_input_uses_the_documented_defaults(tmp_path: Path) -> None:
    args = init.build_parser().parse_args(
        ["--no-input", "--user", "me", "--output", str(tmp_path / "a.jsonc")]
    )
    legacy = init.collect(args, ask=lambda prompt, default: "")

    assert legacy["user"] == "me"
    assert "host" not in legacy and "port" not in legacy
    assert legacy["argo_base_url"] == "https://apps.inside.anl.gov/argoapi"


def test_no_input_without_a_user_is_refused() -> None:
    args = init.build_parser().parse_args(["--no-input"])
    with pytest.raises(init.InitError):
        init.collect(args, ask=lambda prompt, default: "")


def test_answers_fill_the_missing_flags() -> None:
    args = init.build_parser().parse_args([])
    answers = iter(["me", "", "socks5://h:1"])

    def ask(prompt: str, default: str | None) -> str:
        value = next(answers, "")
        return value or (default or "")

    legacy = init.collect(args, ask=ask)

    assert legacy["user"] == "me"
    assert "host" not in legacy and "port" not in legacy
    assert legacy["argo_base_url"] == "https://apps.inside.anl.gov/argoapi"
    assert legacy["default_chat_model"] == ""
    assert legacy["proxy"] == "socks5://h:1"


def test_main_writes_the_document_and_applies_the_proxy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    destination = tmp_path / "argo.jsonc"

    code = init.main(
        [
            "--no-input",
            "--user",
            "me",
            "--model",
            "argo:gpt-4o",
            "--proxy",
            "socks5://127.0.0.1:10801",
            "--output",
            str(destination),
        ]
    )

    assert code == 0
    document = _parse(destination.read_text(encoding="utf-8"))
    # The gateway owns the listen address: the lane never sets host/port.
    assert "host" not in document.get("server", {}) and "port" not in document.get(
        "server", {}
    )
    assert document["providers"]["argo-chat"]["api_key"] == "me"
    assert document["providers"]["argo-chat"]["proxy"] == "socks5://127.0.0.1:10801"
    assert document["models"]["argo:gpt-4o"]["providers"][0]["name"] == "argo-chat"
    assert document["config_version"] == 6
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

    code = init.main(["--no-input", "--user", "me", "--output", str(destination)])

    assert code == 0
    document = _parse(destination.read_text(encoding="utf-8"))
    assert document["providers"]["other"]["api_key"] == "sk-x"
    assert "argo-chat" in document["providers"]
    assert document["models"]["m"] == "other"
    assert "(merged)" in capsys.readouterr().out


def test_force_replaces_the_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    destination = tmp_path / "config.jsonc"
    destination.write_text(
        '{"config_version": 6, "providers": {"other": '
        '{"type": "chat_completions", "base_url": "https://api.openai.com/v1"}}}',
        encoding="utf-8",
    )

    code = init.main(
        ["--no-input", "--user", "me", "--output", str(destination), "--force"]
    )

    assert code == 0
    document = _parse(destination.read_text(encoding="utf-8"))
    assert "other" not in document["providers"]
    assert "argo-chat" in document["providers"]
    assert "(merged)" not in capsys.readouterr().out


def test_main_runs_twice_on_its_own_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    destination = tmp_path / "argo.jsonc"
    args = [
        "--no-input",
        "--user",
        "me",
        "--model",
        "argo:gpt-4o",
        "--output",
        str(destination),
    ]

    assert init.main(args) == 0
    assert init.main(args) == 0
    assert "(merged)" in capsys.readouterr().out

    state = gateway.config_show(destination)
    assert state["migration_pending"] is False
    assert state["document"]["config_version"] == 6


def test_main_reports_a_missing_gateway_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-llm-rosetta"))
    destination = tmp_path / "argo.jsonc"

    code = init.main(["--no-input", "--user", "me", "--output", str(destination)])

    assert code == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert "gateway not installed" in err
    assert not destination.exists()


def test_main_uses_the_gateway_default_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(home))

    code = init.main(["--no-input", "--user", "me"])

    assert code == 0
    destination = home / "config.jsonc"
    assert destination.is_file()
    printed = capsys.readouterr().out
    assert f"wrote {destination}" in printed
    assert "llm-rosetta-gateway" in printed


def test_main_reports_a_missing_gateway_for_the_default_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "no-such-llm-rosetta"))

    code = init.main(["--no-input", "--user", "me"])

    assert code == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert "gateway not installed" in err


def test_main_reports_a_gateway_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LC_ALL", "C")
    destination = tmp_path / "config.jsonc"
    original = json.dumps({"config_version": 1, "providers": {}, "models": {}})
    destination.write_text(original, encoding="utf-8")

    code = init.main(["--no-input", "--user", "me", "--output", str(destination)])

    assert code == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert "behind the current config structure" in err
    assert destination.read_text(encoding="utf-8") == original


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
    destination = tmp_path / "argo.jsonc"
    code = init.main(["--output", str(destination)], ask=_interrupt)

    assert code == 130
    assert not destination.exists()
    assert "Cancelled; no changes written." in capsys.readouterr().err


def test_ctrl_d_writes_nothing_and_exits_130(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", _Tty())
    destination = tmp_path / "argo.jsonc"

    assert init.main(["--output", str(destination)], ask=_eof) == 130
    assert not destination.exists()
