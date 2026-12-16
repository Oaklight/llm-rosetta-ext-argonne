"""Call gateway's machine-readable config channel (ext → gateway subprocess)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any


def _bin() -> str:
    """The dispatcher to call; ``LLM_ROSETTA_BIN`` overrides it (tests, dev)."""
    import os

    return os.environ.get("LLM_ROSETTA_BIN") or "llm-rosetta"


def _error_message(stderr: str, fallback: str) -> str:
    """Return the gateway's own complaint from its JSON error payload."""
    text = stderr.strip()
    if text.startswith("{"):
        try:
            payload = json.loads(text)
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            errors = payload.get("errors")
            if isinstance(errors, list) and errors:
                return "; ".join(str(error) for error in errors)
            error = payload.get("error")
            if error:
                return str(error)
    return text or fallback


def config_show(
    config_path: Path | str | None,
    *,
    as_json: bool = True,
    filter_prefix: str | None = None,
) -> dict[str, Any]:
    args = [_bin(), "gateway", "config", "show"]
    if config_path:
        args += ["--config", str(config_path)]
    if as_json:
        args += ["--json"]
    if filter_prefix:
        args += ["--filter", filter_prefix]
    try:
        proc = subprocess.run(args, check=False, text=True, capture_output=True)
    except FileNotFoundError as exc:
        raise RuntimeError(
            "gateway not installed: pip install llm-rosetta-gateway"
        ) from exc
    if proc.returncode != 0:
        raise RuntimeError(
            _error_message(proc.stderr, f"gateway config show exited {proc.returncode}")
        )
    if not as_json:
        return {"raw": proc.stdout}
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        raise RuntimeError(f"gateway config show returned invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("gateway config show returned a non-object JSON document")
    return data


def config_apply(
    patch: dict[str, Any],
    config_path: Path | str | None,
    *,
    replace: bool = False,
) -> dict[str, Any]:
    args = [_bin(), "gateway", "config", "apply", "--json"]
    if replace:
        args.append("--replace")
    if config_path:
        args += ["--config", str(config_path)]
    try:
        proc = subprocess.run(
            args, input=json.dumps(patch), check=False, text=True, capture_output=True
        )
    except FileNotFoundError as exc:
        raise RuntimeError(
            "gateway not installed: pip install llm-rosetta-gateway"
        ) from exc
    out = proc.stdout or proc.stderr
    try:
        data = (
            json.loads(out)
            if out.strip().startswith("{")
            else {"ok": False, "raw": out}
        )
    except Exception:
        data = {"ok": False, "raw": out, "stderr": proc.stderr}
    if proc.returncode != 0 and data.get("ok") is not False:
        data["ok"] = False
    return data
