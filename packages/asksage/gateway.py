"""Call gateway's machine-readable config channel (ext → gateway subprocess)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

_INSTALL_HINT = "gateway not installed: pip install llm-rosetta-gateway"


class GatewayError(RuntimeError):
    """The gateway CLI is unavailable or refused a request."""


def _bin() -> str:
    """The dispatcher to call; ``LLM_ROSETTA_BIN`` overrides it (tests, dev)."""
    return os.environ.get("LLM_ROSETTA_BIN") or "llm-rosetta"


def _run(
    args: list[str], *, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            args,
            input=stdin,
            check=False,
            text=True,
            capture_output=True,
        )
    except FileNotFoundError as exc:
        raise GatewayError(_INSTALL_HINT) from exc
    except OSError as exc:
        raise GatewayError(f"cannot run the gateway CLI: {exc}") from exc


def _payload(text: str) -> dict[str, Any] | None:
    """Parse a JSON object from command output, or ``None``.

    A log line written before the object (the gateway logs migration steps to
    stderr) must not hide the envelope: try the whole text, then the text from
    its first ``{``.
    """
    stripped = text.strip()
    candidates = [stripped]
    brace = stripped.find("{")
    if brace > 0:
        candidates.append(stripped[brace:])
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _error_text(
    data: dict[str, Any] | None, proc: subprocess.CompletedProcess[str]
) -> str:
    """Return the gateway's own complaint from its JSON envelope or output."""
    if data is not None:
        errors = data.get("errors")
        if isinstance(errors, list) and errors:
            return "; ".join(str(item) for item in errors)
        for key in ("error", "message"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value
    for text in (proc.stderr, proc.stdout):
        if text.strip():
            return text.strip()
    return f"gateway exited with status {proc.returncode}"


def config_show(
    config_path: Path | str | None,
    *,
    as_json: bool = True,
    filter_prefix: str | None = None,
) -> dict[str, Any]:
    """Read the config through ``gateway config show``.

    Raises:
        GatewayError: The CLI is unavailable or the gateway refused the read.
    """
    args = [_bin(), "gateway", "config", "show"]
    if config_path:
        args += ["--config", str(config_path)]
    if as_json:
        args += ["--json"]
    if filter_prefix:
        args += ["--filter", filter_prefix]
    proc = _run(args)
    if proc.returncode != 0:
        data = _payload(proc.stderr) or _payload(proc.stdout)
        raise GatewayError(_error_text(data, proc))
    if not as_json:
        return {"raw": proc.stdout}
    data = _payload(proc.stdout)
    if data is None:
        message = proc.stdout.strip() or "(empty)"
        raise GatewayError(f"gateway config show printed no JSON object: {message}")
    return data


def paths() -> dict[str, Any]:
    """Read the gateway's resolved layout through ``gateway paths``.

    The gateway owns the ROOT and every directory under it, so an extension
    asks for them instead of repeating the platform table.

    Returns:
        The gateway's JSON object; ``paths.config`` is the config file and
        ``paths.root`` the ROOT it lives under.

    Raises:
        GatewayError: The CLI is unavailable or refused the request.
    """
    proc = _run([_bin(), "gateway", "paths", "--json"])
    if proc.returncode != 0:
        data = _payload(proc.stderr) or _payload(proc.stdout)
        raise GatewayError(_error_text(data, proc))
    data = _payload(proc.stdout)
    if data is None:
        message = proc.stdout.strip() or "(empty)"
        raise GatewayError(f"gateway paths printed no JSON object: {message}")
    return data


def config_apply(
    patch: dict[str, Any],
    config_path: Path | str | None,
    *,
    replace: bool = False,
) -> dict[str, Any]:
    """Send *patch* through ``gateway config apply`` and return its answer.

    Raises:
        GatewayError: The CLI is unavailable.
    """
    args = [_bin(), "gateway", "config", "apply", "--json"]
    if replace:
        args.append("--replace")
    if config_path:
        args += ["--config", str(config_path)]
    proc = _run(args, stdin=json.dumps(patch))
    data = _payload(proc.stdout)
    if data is None:
        data = _payload(proc.stderr)
    if data is None:
        data = {"ok": False, "raw": (proc.stderr or proc.stdout).strip()}
    if proc.returncode != 0 and data.get("ok") is not False:
        data["ok"] = False
    if not data.get("ok") and not data.get("errors") and not data.get("error"):
        data["error"] = _error_text(None, proc)
    return data
