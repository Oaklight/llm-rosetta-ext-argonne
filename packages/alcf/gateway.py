"""Call the gateway's machine-readable config and credential channel."""

from __future__ import annotations

import codecs
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

_GATEWAY_MISSING = "gateway not installed: pip install llm-rosetta-gateway"
_TOKEN_FIELD = re.compile(
    r'("(?:access_token|refresh_token|id_token)"\s*:\s*)"[^"]*"'
)


def _bin() -> str:
    """Return the dispatcher to call; ``LLM_ROSETTA_BIN`` overrides it."""
    return os.environ.get("LLM_ROSETTA_BIN") or "llm-rosetta"


def _parse_json(text: str) -> dict[str, Any] | None:
    """Return the JSON object at the end of *text*, or ``None``.

    A shim's interactive prompt may precede the gateway's JSON on stdout, so
    the object is located rather than assuming the whole stream is JSON.
    """
    stripped = (text or "").rstrip()
    if not stripped:
        return None
    decoder = json.JSONDecoder()
    index = 0
    while True:
        index = stripped.find("{", index)
        if index < 0:
            return None
        try:
            value, end = decoder.raw_decode(stripped, index)
        except ValueError:
            index += 1
            continue
        if isinstance(value, dict) and end == len(stripped):
            return value
        index = end if isinstance(value, dict) else index + 1


def _structured_error(data: Any) -> str:
    """Return the message a gateway JSON error object carries."""
    if not isinstance(data, dict):
        return ""
    errors = data.get("errors")
    if isinstance(errors, list) and errors:
        return "; ".join(str(item) for item in errors)
    for key in ("error", "message"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _error_message(proc: subprocess.CompletedProcess[str]) -> str:
    """Return the best error text from a gateway process."""
    for stream in (proc.stderr, proc.stdout):
        detail = _structured_error(_parse_json(stream or ""))
        if detail:
            return detail
    text = (proc.stderr or "").strip() or (proc.stdout or "").strip()
    return text or f"gateway exited with status {proc.returncode}"


def _sanitize(text: str) -> str:
    """Redact token-shaped fields from text that may reach an error message."""
    return _TOKEN_FIELD.sub(r'\1"***"', text)


def config_show(
    config_path: Path | str | None,
    *,
    as_json: bool = True,
    filter_prefix: str | None = None,
) -> dict[str, Any]:
    """Read the config through ``llm-rosetta gateway config show``.

    Raises:
        RuntimeError: The gateway is unavailable, refused the read, or did
            not return JSON.
    """
    args = [_bin(), "gateway", "config", "show"]
    if config_path:
        args += ["--config", str(config_path)]
    if as_json:
        args += ["--json"]
    if filter_prefix:
        args += ["--filter", filter_prefix]
    try:
        proc = subprocess.run(args, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise RuntimeError(_GATEWAY_MISSING) from exc
    except OSError as exc:
        raise RuntimeError(f"cannot run gateway: {exc}") from exc
    if proc.returncode != 0:
        raise RuntimeError(_error_message(proc))
    if not as_json:
        return {"raw": proc.stdout}
    data = _parse_json(proc.stdout)
    if data is None:
        raise RuntimeError(
            f"gateway config show did not return JSON: {_error_message(proc)}"
        )
    return data


def paths() -> dict[str, Any]:
    """Read the gateway's resolved paths through ``gateway paths --json``.

    Raises:
        RuntimeError: The gateway is unavailable, refused the request, or did
            not return JSON.
    """
    args = [_bin(), "gateway", "paths", "--json"]
    try:
        proc = subprocess.run(args, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise RuntimeError(_GATEWAY_MISSING) from exc
    except OSError as exc:
        raise RuntimeError(f"cannot run gateway: {exc}") from exc
    if proc.returncode != 0:
        raise RuntimeError(_error_message(proc))
    data = _parse_json(proc.stdout)
    if data is None:
        raise RuntimeError(
            f"gateway paths did not return JSON: {_error_message(proc)}"
        )
    return data


def config_schema_version() -> int:
    """Ask the gateway for the config schema version it currently writes.

    ``gateway config show --json`` reports the gateway's current
    ``schema_version`` even when no config file exists, so the version is
    read without writing a config file.  When the resolved config cannot be
    read (for example a malformed file that ``--force`` is about to replace),
    the same question is asked about an empty path that does not exist.

    Raises:
        RuntimeError: The gateway is unavailable or reported no version.
    """
    try:
        data = config_show(None)
    except RuntimeError as first:
        with tempfile.TemporaryDirectory(prefix="llm-rosetta-alcf-") as tmp:
            try:
                data = config_show(Path(tmp) / "empty.json")
            except RuntimeError:
                raise first from None
    version = data.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise RuntimeError("gateway did not report a schema_version")
    return version


def config_apply(
    patch: dict[str, Any],
    config_path: Path | str | None,
    *,
    replace: bool = False,
) -> dict[str, Any]:
    """Send *patch* to ``llm-rosetta gateway config apply --json``.

    Raises:
        RuntimeError: The gateway binary could not be started.
    """
    args = [_bin(), "gateway", "config", "apply", "--json"]
    if replace:
        args.append("--replace")
    if config_path:
        args += ["--config", str(config_path)]
    try:
        proc = subprocess.run(
            args,
            input=json.dumps(patch),
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(_GATEWAY_MISSING) from exc
    except OSError as exc:
        raise RuntimeError(f"cannot run gateway: {exc}") from exc
    data = _parse_json(proc.stdout) if proc.stdout.strip() else None
    if data is None:
        data = _parse_json(proc.stderr or "")
    if proc.returncode != 0:
        if data is None:
            return {"ok": False, "errors": [_error_message(proc)]}
        data = dict(data)
        data["ok"] = False
        if not _structured_error(data):
            data["errors"] = [_error_message(proc)]
        return data
    if data is None:
        return {
            "ok": False,
            "errors": ["gateway config apply did not return JSON"],
        }
    return data


class _StderrForwarder:
    """Forward subprocess stderr bytes to ``sys.stderr`` as they arrive."""

    def __init__(self, stream: Any) -> None:
        self._stream = stream
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")

    def write(self, data: bytes) -> None:
        """Decode and emit *data*."""
        self._emit(self._decoder.decode(data))

    def close(self) -> None:
        """Emit any final buffered text."""
        self._emit(self._decoder.decode(b"", final=True))

    def _emit(self, text: str) -> None:
        if not text:
            return
        try:
            self._stream.write(text)
            self._stream.flush()
        except Exception:  # noqa: BLE001 - operator output must not break login
            pass


def _run_interactive(args: list[str]) -> tuple[int, str, str]:
    """Run *args* with stdin inherited, forwarding stderr while capturing it."""
    try:
        proc = subprocess.Popen(
            args,
            stdin=None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(_GATEWAY_MISSING) from exc
    except OSError as exc:
        raise RuntimeError(f"cannot run gateway: {exc}") from exc
    if proc.stdout is None or proc.stderr is None:  # pragma: no cover - PIPE
        proc.kill()
        proc.wait()
        raise RuntimeError("gateway pipes were not opened")
    chunks: list[bytes] = []
    forwarder = _StderrForwarder(sys.stderr)

    def pump() -> None:
        assert proc.stderr is not None
        fd = proc.stderr.fileno()
        try:
            while True:
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                chunks.append(chunk)
                forwarder.write(chunk)
        finally:
            forwarder.close()

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    try:
        stdout_bytes = proc.stdout.read()
        returncode = proc.wait()
    except BaseException:
        proc.kill()
        proc.wait()
        reader.join()
        raise
    reader.join()
    return (
        returncode,
        stdout_bytes.decode("utf-8", "replace"),
        b"".join(chunks).decode("utf-8", "replace"),
    )


def _last_nonempty_line(text: str) -> str:
    """Return the last non-empty line of *text*."""
    for line in reversed((text or "").splitlines()):
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def credential(provider: str, config_path: Path | str | None = None) -> dict[str, Any]:
    """Run the gateway's shim sign-in for *provider* and return its JSON answer.

    The interactive prompt is forwarded from stderr to the operator while the
    subprocess inherits stdin, so the operator can open the URL and paste the
    code.  Only the success JSON object on stdout is parsed; a failure never
    echoes stdout raw because a successful record holds live tokens.

    Raises:
        RuntimeError: The gateway binary could not be started.
    """
    args = [_bin(), "gateway", "credential", provider, "--json"]
    if config_path:
        args += ["--config", str(config_path)]
    returncode, stdout, stderr = _run_interactive(args)
    data = _parse_json(stdout)
    if returncode == 0 and isinstance(data, dict) and data.get("ok") is True:
        return data
    error = ""
    if returncode == 0 and isinstance(data, dict):
        error = _structured_error(data)
    if not error:
        error = _structured_error(_parse_json(stderr))
    if not error:
        error = _last_nonempty_line(stderr)
    if not error:
        error = (
            f"gateway exited with status {returncode}"
            if returncode
            else "gateway refused the sign-in"
        )
    return {
        "ok": False,
        "error": _sanitize(error),
        "stderr": _sanitize((stderr or "").strip()),
    }
