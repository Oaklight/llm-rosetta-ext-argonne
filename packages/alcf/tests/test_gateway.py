"""Tests for the extension's gateway CLI subprocess wrapper."""

from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

from llm_rosetta_ext.alcf import commands, gateway


def _fake_gateway(tmp_path: Path, body: str) -> Path:
    """Write an executable Python stub that stands in for ``llm-rosetta``."""
    path = tmp_path / "fake-gateway"
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def test_credential_parses_prompt_prefixed_json(tmp_path, monkeypatch, capsys) -> None:
    log = tmp_path / "called.json"
    fake = _fake_gateway(
        tmp_path,
        f"""\
import json, sys
open({str(log)!r}, "w").write(json.dumps(sys.argv[1:]))
prompt = (
    "Open this URL in any browser, sign in with your ALCF account, and "
    "paste the code it shows back here:\\n\\n"
    "  https://auth.example/authorize?x=1\\n"
    "Authorization code: "
)
record = {{
    "access_token": "FAKE-SECRET-TOKEN",
    "refresh_token": "FAKE-REFRESH",
    "id_token": "FAKE-ID",
}}
print(prompt + json.dumps({{
    "ok": True,
    "provider": "alcf-tara",
    "record": record,
    "auth_state_dir": "/data/shim-auth/alcf-tara",
}}, indent=2))
""",
    )
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(fake))
    config_path = tmp_path / "config.jsonc"

    result = gateway.credential("alcf-tara", config_path)

    assert result["ok"] is True
    assert result["provider"] == "alcf-tara"
    assert result["record"]["access_token"] == "FAKE-SECRET-TOKEN"
    assert json.loads(log.read_text()) == [
        "gateway",
        "credential",
        "alcf-tara",
        "--json",
        "--config",
        str(config_path),
    ]
    captured = capsys.readouterr()
    assert "FAKE-SECRET-TOKEN" not in captured.out + captured.err
    assert "FAKE-REFRESH" not in captured.out + captured.err


def test_login_succeeds_with_prompt_prefixed_json_and_no_token_output(
    tmp_path, monkeypatch, capsys
) -> None:
    fake = _fake_gateway(
        tmp_path,
        """\
import json, os, sys
args = sys.argv[1:]
if args[:2] == ["gateway", "paths"]:
    home = os.environ["LLM_ROSETTA_HOME"]
    print(json.dumps({"paths": {"root": home, "config": home + "/config.jsonc"}}))
elif args[:3] == ["gateway", "config", "show"]:
    print(json.dumps({"document": {
        "config_version": 6,
        "providers": {"alcf-tara": {"shim": "alcf_tara--chat_completions"}},
        "models": {},
    }}))
elif args[:2] == ["gateway", "credential"]:
    print(
        "Open this URL in any browser, sign in, and paste the code it shows back here:\\n"
        "  https://auth.example/authorize?x=1\\n"
        "Authorization code: " + json.dumps({
            "ok": True,
            "provider": args[2],
            "record": {
                "access_token": "FAKE-SECRET-TOKEN",
                "refresh_token": "FAKE-REFRESH",
            },
            "auth_state_dir": "/data/shim-auth/alcf-tara",
        }),
        flush=True,
    )
else:
    sys.exit(2)
""",
    )
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(fake))
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    (tmp_path / "config.jsonc").write_text("{}", encoding="utf-8")

    assert commands.login(["--provider", "alcf-tara"]) == 0

    captured = capsys.readouterr()
    assert "alcf-tara" in captured.out
    for secret in ("FAKE-SECRET-TOKEN", "FAKE-REFRESH", "access_token"):
        assert secret not in captured.out + captured.err


def test_credential_forwards_the_prompt_from_stderr(tmp_path, monkeypatch, capsys) -> None:
    fake = _fake_gateway(
        tmp_path,
        """\
import json, sys
print("Open this URL in any browser", file=sys.stderr, flush=True)
sys.stderr.write("Authorization code: ")
sys.stderr.flush()
sys.stdin.readline()
print(json.dumps({
    "ok": True,
    "provider": "alcf-tara",
    "record": {"access_token": "FAKE-SECRET-TOKEN"},
    "auth_state_dir": "/data/shim-auth/alcf-tara",
}))
""",
    )
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(fake))

    result = gateway.credential("alcf-tara", None)

    assert result["ok"] is True
    captured = capsys.readouterr()
    assert "Open this URL" in captured.err
    assert "Authorization code:" in captured.err
    assert "FAKE-SECRET-TOKEN" not in captured.out + captured.err


def test_credential_failure_never_echoes_stdout_tokens(tmp_path, monkeypatch) -> None:
    fake = _fake_gateway(
        tmp_path,
        """\
import json, sys
print("Open this URL in any browser")
print(json.dumps({
    "ok": True,
    "provider": "alcf-tara",
    "record": {
        "access_token": "FAKE-SECRET-TOKEN",
        "refresh_token": "FAKE-REFRESH",
    },
}))
print("Sign-in failed: the code was rejected", file=sys.stderr)
sys.exit(1)
""",
    )
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(fake))

    result = gateway.credential("alcf-tara", None)

    assert result["ok"] is False
    assert "raw" not in result
    assert "the code was rejected" in result["error"]
    assert "FAKE-SECRET-TOKEN" not in json.dumps(result)
    assert "FAKE-REFRESH" not in json.dumps(result)


def test_credential_uses_the_structured_error_on_stderr(tmp_path, monkeypatch) -> None:
    fake = _fake_gateway(
        tmp_path,
        """\
import json, sys
print(json.dumps({
    "ok": False,
    "errors": ["Unknown provider 'alcf-tara'. Configured providers: (none)"],
}), file=sys.stderr)
sys.exit(1)
""",
    )
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(fake))

    result = gateway.credential("alcf-tara", None)

    assert result["ok"] is False
    assert "Unknown provider" in result["error"]


def test_config_show_raises_the_gateways_structured_error(tmp_path, monkeypatch) -> None:
    fake = _fake_gateway(
        tmp_path,
        """\
import json, sys
print(json.dumps({"ok": False, "errors": ["config is broken"]}), file=sys.stderr)
sys.exit(2)
""",
    )
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(fake))

    with pytest.raises(RuntimeError, match="config is broken"):
        gateway.config_show(tmp_path / "config.jsonc")


def test_config_apply_builds_the_command_and_returns_gateway_errors(
    tmp_path, monkeypatch
) -> None:
    log = tmp_path / "called.json"
    fake = _fake_gateway(
        tmp_path,
        f"""\
import json, sys
data = json.load(sys.stdin)
open({str(log)!r}, "w").write(json.dumps({{"argv": sys.argv[1:], "patch": data}}))
if "--replace" in sys.argv[1:]:
    print(json.dumps({{"ok": True, "changed_keys": {{"providers": ["alcf-tara"]}}}}))
else:
    print(json.dumps({{"ok": False, "errors": ["provider 'alcf-tara': invalid"]}}), file=sys.stderr)
    sys.exit(1)
""",
    )
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(fake))
    path = tmp_path / "config.jsonc"

    ok = gateway.config_apply({"providers": {"alcf-tara": {}}}, path, replace=True)
    assert ok["ok"] is True
    called = json.loads(log.read_text())
    assert called["argv"] == [
        "gateway",
        "config",
        "apply",
        "--json",
        "--replace",
        "--config",
        str(path),
    ]
    assert called["patch"] == {"providers": {"alcf-tara": {}}}

    refused = gateway.config_apply({"providers": {"alcf-tara": {}}}, path)
    assert refused["ok"] is False
    assert "invalid" in refused["errors"][0]


def test_config_schema_version_asks_show_without_writing_a_config(
    tmp_path, monkeypatch
) -> None:
    seen = tmp_path / "seen.json"
    fake = _fake_gateway(
        tmp_path,
        f"""\
import json, sys
open({str(seen)!r}, "w").write(json.dumps(sys.argv[1:]))
print(json.dumps({{
    "document": {{"config_version": 6, "providers": {{}}, "models": {{}}}},
    "schema_version": 6,
    "migration_pending": False,
}}))
""",
    )
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(fake))
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path / "home"))

    assert gateway.config_schema_version() == 6
    argv = json.loads(seen.read_text())
    assert argv == ["gateway", "config", "show", "--json"]
    assert not any(arg.endswith("config.jsonc") for arg in argv)
    assert not (tmp_path / "home").exists()


def test_config_schema_version_falls_back_when_the_config_is_unreadable(
    tmp_path, monkeypatch
) -> None:
    log = tmp_path / "seen.jsonl"
    fake = _fake_gateway(
        tmp_path,
        f"""\
import json, sys
with open({str(log)!r}, "a") as handle:
    handle.write(json.dumps(sys.argv[1:]) + "\\n")
if "--config" not in sys.argv[1:]:
    print(json.dumps({{"ok": False, "errors": ["config is broken"]}}), file=sys.stderr)
    sys.exit(2)
print(json.dumps({{"schema_version": 7}}))
""",
    )
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(fake))

    assert gateway.config_schema_version() == 7
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert calls[0] == ["gateway", "config", "show", "--json"]
    probe = calls[1][calls[1].index("--config") + 1]
    assert probe.endswith("empty.json")
    assert not Path(probe).exists()


def test_paths_asks_the_gateway(tmp_path, monkeypatch) -> None:
    seen = tmp_path / "seen.json"
    fake = _fake_gateway(
        tmp_path,
        f"""\
import json, sys
open({str(seen)!r}, "w").write(json.dumps(sys.argv[1:]))
print(json.dumps({{"paths": {{"root": "/root", "config": "/root/config.jsonc"}}}}))
""",
    )
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(fake))

    data = gateway.paths()
    assert data["paths"]["config"] == "/root/config.jsonc"
    assert json.loads(seen.read_text()) == ["gateway", "paths", "--json"]


def test_missing_gateway_raises_a_runtime_error(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("LLM_ROSETTA_BIN", str(tmp_path / "missing-gateway"))

    with pytest.raises(RuntimeError, match="gateway not installed"):
        gateway.config_show(tmp_path / "config.jsonc")
    with pytest.raises(RuntimeError, match="gateway not installed"):
        gateway.config_apply({}, tmp_path / "config.jsonc")
    with pytest.raises(RuntimeError, match="gateway not installed"):
        gateway.paths()
    with pytest.raises(RuntimeError, match="gateway not installed"):
        gateway.config_schema_version()
    with pytest.raises(RuntimeError, match="gateway not installed"):
        gateway.credential("alcf-tara", None)
