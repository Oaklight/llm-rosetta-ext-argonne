"""Translate a legacy ``argo-proxy`` config into a gateway JSONC document.

The old proxy read a flat YAML file (``config_version: "3"``); the gateway
reads a JSONC document with a ``providers`` map, a ``models`` map and a
``server`` section.  This module owns the translation and nothing else: it
takes parsed data in and returns a dict (plus a rendered document), so the
rules are testable without touching disk.

Mapping
-------
===========================  ==================================================
legacy                       gateway
===========================  ==================================================
``host`` / ``port``          ``server.host`` / ``server.port``
``socket``                   ``server.socket``
``user``                     ``api_key`` on every Argo provider (the account)
``argo_base_url``            per-lane ``base_url`` under the three Argo shims
``default_chat_model``       one model entry with all three Argo lanes
===========================  ==================================================

The tunnel is not part of the document: outside the Argonne network the
operator runs ``llm-rosetta argo tunnel auth`` once and sets each provider's
``proxy`` to the URL that command prints.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Sequence
from typing import Any, Mapping

from llm_rosetta.contracts.yaml import load as load_yaml

from .gateway import config_apply as _gw_apply
from .gateway import config_show as _gw_show

#: Where the old proxy looked for its config, in its own order.
LEGACY_NAMES = (
    "config.yaml",
    "~/.config/argoproxy/config.yaml",
    "~/.argoproxy/config.yaml",
)
#: The Argo API base the shims default to.
DEFAULT_BASE_URL = "https://apps.inside.anl.gov/argoapi"
#: The bind address and port the old proxy used.
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 44497
#: One gateway provider per Argo lane, and the path suffix of its base URL.
LANES = (
    ("argo-chat", "argo--chat_completions", "/v1"),
    ("argo-messages", "argo--messages", ""),
    ("argo-responses", "argo--open_responses", "/v1"),
)
#: The OpenAI-format embeddings lane.  It is a provider only; embedding models
#: are added in the admin panel or with ``--models``-style declarations.
EMBEDDINGS = ("argo-embeddings", "argo--embeddings", "/v1")
#: The extension index and the selectors the gateway installs on start.
EXTENSIONS = {"sources": ["argonne"], "install": ["argonne:argo"]}


class MigrationError(ValueError):
    """The legacy document cannot become a gateway config."""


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
    """Return the legacy YAML to read, or ``None`` when none exists.

    An explicit path is honored even when missing; the caller turns that into
    an error, because silently searching elsewhere would hide a typo.
    """
    if explicit:
        return Path(explicit).expanduser()
    for name in LEGACY_NAMES:
        candidate = Path(name).expanduser()
        if candidate.is_file():
            return candidate
    return None


def load_legacy(path: Path) -> dict[str, Any]:
    """Parse the legacy YAML file as a mapping.

    Raises:
        MigrationError: The file is missing, is not YAML, or is not a mapping.
    """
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


def _base_url(legacy: Mapping[str, Any]) -> str:
    return str(legacy.get("argo_base_url") or DEFAULT_BASE_URL).rstrip("/")


def _port(value: Any) -> int:
    try:
        return int(value) if value not in (None, "") else 44497
    except (TypeError, ValueError):
        return 44497


def _model_name(value: Any) -> str:
    """A safe display name for the optional ``default_chat_model``."""
    text = str(value or "").strip()
    return text


def build_document(legacy: Mapping[str, Any]) -> dict[str, Any]:
    """Return the gateway config for one legacy Argo document.

    Raises:
        MigrationError: The legacy file names no account, so no provider could
            carry a credential.
    """
    user = str(legacy.get("user") or "").strip()
    if not user:
        raise MigrationError(
            "the legacy config has no 'user': Argo authenticates with the "
            "ANL account name, so migration cannot build a credential"
        )

    base = _base_url(legacy)
    providers: dict[str, Any] = {}
    for name, shim, suffix in LANES:
        providers[name] = {
            "shim": shim,
            "api_key": user,
            "base_url": base + suffix,
        }
    providers[EMBEDDINGS[0]] = {
        "embeddings_shim": EMBEDDINGS[1],
        "api_key": user,
        "base_url": base + EMBEDDINGS[2],
    }

    server: dict[str, Any] = {
        "host": str(legacy.get("host") or DEFAULT_HOST),
        "port": _port(legacy.get("port")),
    }
    if socket := str(legacy.get("socket") or "").strip():
        server["socket"] = socket

    models: dict[str, Any] = {}
    if model := _model_name(legacy.get("default_chat_model")):
        models[model] = {
            "providers": [
                {"name": name, "upstream_model": model}
                for name, _shim, _suffix in LANES
            ],
            "capabilities": ["text", "tools", "reasoning"],
        }

    return {
        "config_version": 1,
        "extensions": EXTENSIONS,
        "providers": providers,
        "models": models,
        "server": server,
    }


def render(
    document: Mapping[str, Any],
    *,
    source: str,
    generator: str = "llm-rosetta argo migrate",
) -> str:
    """Render *document* as a JSONC file with a short header."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    migrated = generator.endswith("migrate")
    header = [
        f"// Generated by `{generator}`.",
        f"//   source:    {source}",
        f"//   generated: {stamp}",
        "//",
        "// `extensions.install` asks the gateway to fetch the Argo shims from",
        "// https://github.com/Oaklight/llm-rosetta-ext-argonne on start.",
        "// Outside the Argonne network, run `llm-rosetta argo tunnel auth` once",
        "// and add the `proxy` URL it prints to each provider.",
    ]
    if migrated:
        header += [
            "//",
            "// The model list is not in the legacy file; open the admin panel and use",
            "// Fetch models, then add the ids here.",
        ]
    return "\n".join(header) + "\n" + json.dumps(document, indent=2) + "\n"


def write(path: Path, text: str, *, force: bool = False) -> bool:
    """Write *text* to *path* (mode 0600).

    Returns:
        ``True`` when the file was written, ``False`` when it already existed
        and *force* was not set.

    Raises:
        MigrationError: The parent directory cannot be created or the file
            cannot be written.
    """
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

    The Argo providers and models are replaced; every other provider, model
    and top-level key is preserved, and the gateway's own ``server`` section
    is never overwritten.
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
    generator: str = "llm-rosetta argo migrate",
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


def start_command(path: Path) -> str:
    """The command that serves the config."""
    try:
        default = path.resolve() == default_config_path()
    except OSError:
        default = False
    if default:
        return "llm-rosetta-gateway"
    return f'llm-rosetta gateway serve --config "{path}"'


__all__ = [
    "EXTENSIONS",
    "LANES",
    "MigrationError",
    "build_document",
    "default_config_path",
    "find_legacy",
    "load_document",
    "load_legacy",
    "merge_document",
    "render",
    "start_command",
    "strip_jsonc",
    "write",
    "write_document",
]


def build_parser() -> argparse.ArgumentParser:
    """Return the ``llm-rosetta argo migrate`` parser."""
    parser = argparse.ArgumentParser(
        prog="llm-rosetta argo migrate",
        description=(
            "Translate a legacy argo-proxy config.yaml into a gateway config "
            "and print the command that serves it."
        ),
    )
    parser.add_argument(
        "config",
        nargs="?",
        help="legacy config.yaml (default: ./config.yaml, then the old config dirs)",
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
        "--proxy",
        help="set this proxy URL on every provider (the Argo tunnel's proxy-url)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Migrate, write, and print the gateway start command."""
    args = build_parser().parse_args(argv)
    legacy_path = find_legacy(args.config)
    if legacy_path is None or not legacy_path.is_file():
        where = args.config or ", ".join(LEGACY_NAMES)
        print(
            f"no legacy config found (looked at {where}); create a new one with "
            "`llm-rosetta argo init`",
            file=sys.stderr,
        )
        return 2
    try:
        document = build_document(load_legacy(legacy_path))
        if args.proxy:
            for provider in document["providers"].values():
                provider["proxy"] = args.proxy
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
    print(f"  {start_command(destination)}")
    return 0


__all__ = [
    "EXTENSIONS",
    "LANES",
    "MigrationError",
    "build_document",
    "build_parser",
    "default_config_path",
    "find_legacy",
    "load_legacy",
    "main",
    "render",
    "start_command",
    "write",
]
