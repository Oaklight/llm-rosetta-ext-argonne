"""Translate a legacy ``asksage-proxy`` config into a gateway JSONC document.

The old package read a flat YAML file; the gateway reads a JSONC document with
a ``providers`` map, a ``models`` map and a ``server`` section.  This module
owns the translation and the one free model probe; it does not start anything.

Mapping
-------
===========================  ==================================================
legacy                       gateway
===========================  ==================================================
``host`` / ``port``          ``server.host`` / ``server.port``
``api_keys[].key``           one ``providers.<name>.api_key`` per key
``api_keys[].weight``        the provider's weight in every model entry
``api_key`` (deprecated)     one ``providers.asksage`` entry
``asksage_server_base_url``  ``base_url`` = ``<server>/openai/v1``
``timeout_seconds``          ``server.upstream_timeout``
``available_models.json``    the ``models`` map (or one free probe)
===========================  ==================================================

``cert_path`` is not a gateway setting: the operator exports it as
``SSL_CERT_FILE`` in the environment that starts the gateway, and
:func:`start_command` shows that prefix.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from llm_rosetta.contracts.yaml import load as load_yaml

from .gateway import config_apply as _gw_apply
from .gateway import config_show as _gw_show

#: The AskSage shim the generated providers use.
CHAT_SHIM = "asksage--chat_completions"
#: Path appended to the legacy server base URL for the chat lane.
CHAT_PATH = "/openai/v1"
DEFAULT_SERVER_BASE_URL = "https://api.asksage.anl.gov/server"
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 50733
DEFAULT_TIMEOUT_SECONDS = 30.0
#: The extension index and the selector the gateway installs on start.
EXTENSIONS = {"sources": ["argonne"], "install": ["argonne:asksage"]}
#: Where the old server kept its validated model cache.
LEGACY_MODEL_CACHE = "available_models.json"
#: Search order the old server documented.
LEGACY_NAMES = (
    "config.yaml",
    "~/.config/asksage_proxy/config.yaml",
)
#: Network budget for the one model probe.
PROBE_TIMEOUT = 5.0

_SAFE_NAME = re.compile(r"[^A-Za-z0-9_.-]+")


class MigrationError(ValueError):
    """The legacy document cannot become a gateway config."""


@dataclass(frozen=True)
class ApiKey:
    """One legacy API key, normalized for the gateway config."""

    key: str
    weight: int
    name: str


def _root() -> Path:
    """The gateway's one ROOT.

    ``llm_rosetta.api.paths`` owns the table from 0.14.0.dev57 on.  A core
    from before that release has no such name, and the extension still has to
    run against it: the same table is applied here with the standard library.
    """
    try:
        from llm_rosetta.api import paths
    except ImportError:
        pass
    else:
        return paths.root()
    raw = os.environ.get("LLM_ROSETTA_HOME")
    if raw:
        path = Path(raw).expanduser()
        return path if path.is_absolute() else Path(os.path.abspath(path))
    home = Path.home()
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA")
        if base and os.path.isabs(base):
            return Path(base) / "llm-rosetta"
        return home / "AppData" / "Local" / "llm-rosetta"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "llm-rosetta"
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg and os.path.isabs(xdg):
        return Path(xdg) / "llm-rosetta"
    return home / ".local" / "share" / "llm-rosetta"


def default_config_path() -> Path:
    """Return the gateway config ``migrate`` writes and ``config`` reads.

    The gateway has one config at the ROOT; there is no per-vendor file.
    ``LLM_ROSETTA_HOME`` moves it with the rest of the ROOT.
    """
    return _root() / "config.jsonc"


def find_legacy(explicit: str | Path | None = None) -> Path | None:
    """Return the legacy YAML to read, or ``None`` when none exists."""
    if explicit:
        return Path(explicit).expanduser()
    for name in LEGACY_NAMES:
        candidate = Path(name).expanduser()
        if candidate.is_file():
            return candidate
    return None


def load_legacy(path: Path) -> dict[str, Any]:
    """Parse the legacy YAML file as a mapping."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise MigrationError(f"cannot read {path}: {exc}") from exc
    try:
        document = load_yaml(text)
    except Exception as exc:  # noqa: BLE001 - any parse failure is fatal here
        raise MigrationError(f"{path} is not valid YAML: {exc}") from exc
    if not isinstance(document, dict):
        raise MigrationError(f"{path} must contain a YAML mapping")
    return document


# ---------------------------------------------------------------------------
# Legacy fields
# ---------------------------------------------------------------------------


def _as_weight(value: Any) -> int:
    try:
        weight = float(value)
    except (TypeError, ValueError):
        return 1
    if weight != weight or weight in (float("inf"), float("-inf")):
        return 1
    return max(1, round(weight))


def _as_name(value: Any, index: int) -> str:
    raw = str(value or "").strip()
    if not raw:
        return str(index)
    cleaned = _SAFE_NAME.sub("-", raw).strip("-")
    return cleaned or str(index)


def normalize_keys(legacy: Mapping[str, Any]) -> list[ApiKey]:
    """Return the legacy API keys in declared order."""
    keys: list[ApiKey] = []
    entries = legacy.get("api_keys")
    if isinstance(entries, list):
        for index, entry in enumerate(entries, start=1):
            if isinstance(entry, str):
                entry = {"key": entry}
            if not isinstance(entry, Mapping):
                continue
            value = entry.get("key")
            if not isinstance(value, str) or not value.strip():
                continue
            keys.append(
                ApiKey(
                    key=value.strip(),
                    weight=_as_weight(entry.get("weight", 1)),
                    name=_as_name(entry.get("name"), index),
                )
            )
    single = legacy.get("api_key")
    if not keys and isinstance(single, str) and single.strip():
        keys.append(ApiKey(key=single.strip(), weight=1, name="1"))
    if not keys:
        raise MigrationError("the legacy config has no api_key or api_keys")
    return keys


def provider_names(keys: Iterable[ApiKey]) -> list[str]:
    """Return one provider name per key, de-duplicated."""
    key_list = list(keys)
    if len(key_list) == 1:
        return ["asksage"]
    names: list[str] = []
    for key in key_list:
        candidate = f"asksage-{key.name}"
        if candidate in names:
            suffix = 2
            while f"{candidate}-{suffix}" in names:
                suffix += 1
            candidate = f"{candidate}-{suffix}"
        names.append(candidate)
    return names


def server_base_url(legacy: Mapping[str, Any]) -> str:
    value = legacy.get("asksage_server_base_url") or DEFAULT_SERVER_BASE_URL
    return str(value).rstrip("/")


def _port(value: Any) -> int:
    try:
        return int(value) if value not in (None, "") else DEFAULT_PORT
    except (TypeError, ValueError):
        return DEFAULT_PORT


def _timeout(value: Any) -> float:
    try:
        return float(value) if value not in (None, "") else DEFAULT_TIMEOUT_SECONDS
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_SECONDS


def models_from_cache(cache_path: Path) -> list[str]:
    """Read the ids the old server had validated, if the cache is readable."""
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    chat = data.get("chat_models") if isinstance(data, Mapping) else None
    return [str(model) for model in chat] if isinstance(chat, Mapping) else []


def probe_models(
    base_url: str,
    api_key: str,
    *,
    timeout: float = PROBE_TIMEOUT,
    opener: Callable[..., Any] = urllib.request.urlopen,
) -> list[str]:
    """List the upstream model ids once, without spending tokens."""
    url = f"{base_url.rstrip('/')}{CHAT_PATH}/models"
    request = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
    )
    try:
        with opener(request, timeout=timeout) as response:
            payload = json.loads(response.read())
    except (OSError, ValueError, urllib.error.URLError):
        return []
    data = payload.get("data") if isinstance(payload, Mapping) else None
    if not isinstance(data, list):
        return []
    return [
        str(item["id"]) for item in data if isinstance(item, Mapping) and "id" in item
    ]


# ---------------------------------------------------------------------------
# Document
# ---------------------------------------------------------------------------


def _models(
    model_ids: Iterable[str], names: list[str], weights: list[int]
) -> dict[str, Any]:
    table: dict[str, Any] = {}
    for model in model_ids:
        if len(names) == 1:
            table[model] = names[0]
        else:
            table[model] = {
                "providers": [
                    {"name": name, "weight": weight}
                    for name, weight in zip(names, weights)
                ]
            }
    return table


def build_document(
    legacy: Mapping[str, Any], model_ids: Iterable[str]
) -> dict[str, Any]:
    """Return the gateway config for one legacy AskSage document."""
    keys = normalize_keys(legacy)
    names = provider_names(keys)
    base = server_base_url(legacy)
    email = str(legacy.get("email") or "").strip()
    providers: dict[str, Any] = {}
    for name, api_key in zip(names, keys):
        entry: dict[str, Any] = {
            "shim": CHAT_SHIM,
            "base_url": base + CHAT_PATH,
            "api_key": api_key.key,
        }
        if email:
            entry["auth_fields"] = {"email": email}
        providers[name] = entry
    return {
        "config_version": 1,
        "extensions": EXTENSIONS,
        "providers": providers,
        "models": _models(model_ids, names, [key.weight for key in keys]),
        "server": {
            "host": str(legacy.get("host") or DEFAULT_HOST),
            "port": _port(legacy.get("port")),
            "upstream_timeout": _timeout(legacy.get("timeout_seconds")),
        },
    }


def render(
    document: Mapping[str, Any],
    *,
    source: str,
    generator: str = "llm-rosetta asksage migrate",
) -> str:
    """Render *document* as a JSONC file with a short header."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    header = [
        f"// Generated by `{generator}`.",
        f"//   source:    {source}",
        f"//   generated: {stamp}",
        "//",
        "// `extensions.install` asks the gateway to fetch the AskSage shims from",
        "// https://github.com/Oaklight/llm-rosetta-ext-argonne on start.",
        "// The shims' token exchange needs the account email: set Account email",
        "// on the provider, or export ASKSAGE_TOKEN_EMAIL (your ANL email).",
        "// A legacy `cert_path` becomes SSL_CERT_FILE in the gateway's environment.",
    ]
    return "\n".join(header) + "\n" + json.dumps(document, indent=2) + "\n"


def write(path: Path, text: str, *, force: bool = False) -> bool:
    """Write *text* to *path* (mode 0600); ``False`` when it already exists."""
    if path.exists() and not force:
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o600)
    except OSError as exc:
        raise MigrationError(f"cannot write {path}: {exc}") from exc
    return True


def strip_jsonc(text: str) -> str:
    """Drop comments and trailing commas so *text* parses as JSON."""
    out: list[str] = []
    index = 0
    length = len(text)
    in_string = False
    escaped = False
    while index < length:
        char = text[index]
        if in_string:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            out.append(char)
            index += 1
            continue
        if char == "/" and index + 1 < length and text[index + 1] == "/":
            while index < length and text[index] not in "\r\n":
                index += 1
            continue
        if char == "/" and index + 1 < length and text[index + 1] == "*":
            index += 2
            while index + 1 < length and not (
                text[index] == "*" and text[index + 1] == "/"
            ):
                index += 1
            index += 2
            continue
        out.append(char)
        index += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def load_document(path: Path) -> dict[str, Any]:
    """Read the gateway config through the gateway itself.

    Raises:
        MigrationError: The gateway is unavailable or refused the read.
    """
    try:
        data = _gw_show(path)
    except Exception as exc:  # noqa: BLE001 - gateway's own words
        raise MigrationError(f"cannot read {path} through the gateway: {exc}") from exc
    document = data.get("document")
    if not isinstance(document, dict):
        raise MigrationError(f"the gateway returned no config document for {path}")
    return document


def merge_document(
    existing: Mapping[str, Any], incoming: Mapping[str, Any]
) -> dict[str, Any]:
    """Fold this extension's entries into an existing gateway config.

    The AskSage providers and models are replaced; every other provider,
    model and top-level key is preserved, and the gateway's own ``server``
    section is never overwritten.
    """
    document = dict(existing)
    for section in ("providers", "models"):
        current = document.get(section)
        if current is None:
            current = {}
        if not isinstance(current, dict):
            raise MigrationError(f"the existing config has a non-object {section!r}")
        merged = dict(current)
        merged.update(incoming.get(section) or {})
        document[section] = merged

    wanted = incoming.get("extensions")
    if isinstance(wanted, dict):
        current = document.get("extensions")
        if not isinstance(current, dict):
            current = {}
        merged = dict(current)
        for key, value in wanted.items():
            if isinstance(merged.get(key), list) and isinstance(value, list):
                merged[key] = merged[key] + [
                    item for item in value if item not in merged[key]
                ]
            elif key not in merged:
                merged[key] = value
        document["extensions"] = merged

    # Keep the version the file already declares; an unversioned file is the
    # gateway's current schema, so never stamp an older one onto it.
    if "server" not in document and "server" in incoming:
        document["server"] = incoming["server"]
    return document


def write_document(
    path: Path,
    incoming: Mapping[str, Any],
    *,
    source: str,
    generator: str = "llm-rosetta asksage migrate",
    force: bool = False,
) -> bool:
    """Write *incoming*, merging into an existing config unless *force*.

    Returns:
        ``True`` when an existing file was merged into, ``False`` when the
        file was created or replaced.

    Raises:
        MigrationError: The existing file cannot be read or the result cannot
            be written.
    """
    merged = path.exists() and not force
    existing: dict[str, Any] = {}
    if merged:
        existing = load_document(path)
    elif path.exists():
        # A forced replace must still name the entries it removes, and a file
        # the operator could not read is replaced whole rather than refused.
        try:
            existing = load_document(path)
        except MigrationError:
            existing = {}
    document = merge_document(existing, incoming) if merged else dict(incoming)
    # The patch names only this extension's own entries; a forced replace also
    # names what it removes, since a patch never deletes what it does not
    # mention.
    patch = {
        key: dict(incoming[key])
        for key in ("providers", "models")
        if isinstance(incoming.get(key), dict)
    }
    # The gateway owns the listen address: an existing server section is kept,
    # a document without one takes the legacy values.
    if isinstance(incoming.get("server"), dict) and not existing.get("server"):
        patch["server"] = dict(incoming["server"])
    if "extensions" in document:
        patch["extensions"] = document["extensions"]
    result = _gw_apply(patch, path, replace=force)
    if not result.get("ok"):
        errors = result.get("errors") or [
            str(result.get("error") or result.get("raw") or "apply failed")
        ]
        raise MigrationError("; ".join(errors))
    return merged


def start_command(path: Path, *, cert_path: Any = None) -> str:
    """The command that serves the config."""
    prefix = ""
    if isinstance(cert_path, str) and cert_path.strip():
        prefix = f'SSL_CERT_FILE="{Path(cert_path).expanduser()}" '
    try:
        default = path.resolve() == default_config_path()
    except OSError:
        default = False
    if default:
        return f"{prefix}llm-rosetta-gateway"
    return f'{prefix}llm-rosetta gateway serve --config "{path}"'


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Return the ``llm-rosetta asksage migrate`` parser."""
    parser = argparse.ArgumentParser(
        prog="llm-rosetta asksage migrate",
        description=(
            "Translate a legacy asksage-proxy config.yaml into a gateway config "
            "and print the command that serves it."
        ),
    )
    parser.add_argument(
        "config", nargs="?", help="legacy config.yaml (default: search the old paths)"
    )
    parser.add_argument(
        "--output",
        "-o",
        help="where to write (default: <ROOT>/config.jsonc)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace an existing config instead of merging into it",
    )
    parser.add_argument(
        "--print", action="store_true", help="print the document instead of writing it"
    )
    parser.add_argument(
        "--no-probe",
        action="store_true",
        help="do not call /models when the old cache is missing",
    )
    return parser


def _seed_models(
    legacy: Mapping[str, Any], legacy_path: Path, no_probe: bool
) -> list[str]:
    cached = models_from_cache(legacy_path.parent / LEGACY_MODEL_CACHE)
    if cached or no_probe:
        return cached
    keys = normalize_keys(legacy)
    return probe_models(server_base_url(legacy), keys[0].key)


def main(argv: Sequence[str] | None = None) -> int:
    """Migrate, write, and print the gateway start command."""
    args = build_parser().parse_args(argv)
    legacy_path = find_legacy(args.config)
    if legacy_path is None or not legacy_path.is_file():
        where = args.config or ", ".join(LEGACY_NAMES)
        print(f"no legacy config found (looked at {where})", file=sys.stderr)
        return 2
    try:
        legacy = load_legacy(legacy_path)
        document = build_document(
            legacy, _seed_models(legacy, legacy_path, args.no_probe)
        )
        destination = (
            Path(args.output).expanduser() if args.output else default_config_path()
        )
        if args.print:
            print(render(document, source=str(legacy_path)), end="")
            return 0
        merged = write_document(
            destination, document, source=str(legacy_path), force=args.force
        )
    except MigrationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {destination}" + (" (merged)" if merged else ""))
    print("start it with:")
    print(f"  {start_command(destination, cert_path=legacy.get('cert_path'))}")
    return 0


__all__ = [
    "CHAT_SHIM",
    "EXTENSIONS",
    "LEGACY_NAMES",
    "MigrationError",
    "build_document",
    "build_parser",
    "default_config_path",
    "find_legacy",
    "load_document",
    "load_legacy",
    "main",
    "merge_document",
    "models_from_cache",
    "normalize_keys",
    "probe_models",
    "provider_names",
    "render",
    "server_base_url",
    "start_command",
    "strip_jsonc",
    "write",
    "write_document",
]
