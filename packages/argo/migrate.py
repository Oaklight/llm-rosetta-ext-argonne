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
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from llm_rosetta.contracts.yaml import load as load_yaml

from .gateway import config_apply as _gw_apply
from .gateway import config_show as _gw_show
from .gateway import paths as _gw_paths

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
#: The gateway config schema this extension writes.  The gateway accepts older
#: versions by migrating them, but a file stamped with an old version would be
#: read as migration-pending and the next ``gateway config apply`` would refuse
#: it; a new document must therefore carry the current version (the pinned
#: gateway's ``CURRENT_VERSION``).
CONFIG_VERSION = 6


class MigrationError(ValueError):
    """The legacy document cannot become a gateway config."""


def _config_path_from_paths(data: Mapping[str, Any]) -> str | None:
    """Return the config path named by ``gateway paths --json``."""
    paths = data.get("paths")
    if not isinstance(paths, dict):
        return None
    config = paths.get("config")
    if isinstance(config, str) and config:
        return config
    root = paths.get("root")
    if isinstance(root, str) and root:
        return str(Path(root) / "config.jsonc")
    return None


def default_config_path() -> Path:
    """Return the gateway config ``migrate`` writes and ``config`` reads.

    The gateway owns its ROOT and directory table, including the effect of
    ``LLM_ROSETTA_HOME``; ask it through ``llm-rosetta gateway paths`` instead
    of keeping a second copy here.

    Raises:
        MigrationError: The gateway is unavailable or returned no config path.
    """
    try:
        data = _gw_paths()
    except Exception as exc:  # noqa: BLE001 - gateway's own words
        raise MigrationError(f"cannot resolve the gateway config path: {exc}") from exc
    config = _config_path_from_paths(data)
    if config is None:
        raise MigrationError(
            "the gateway paths command returned no paths.config or paths.root"
        )
    return Path(config)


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
        "embeddings": {"shim": EMBEDDINGS[1]},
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
        "config_version": CONFIG_VERSION,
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


#: The records ``gateway config show --json`` derives from a document.
REFERENCE_KEYS = (
    "model_to_providers",
    "provider_to_models",
    "model_lanes",
    "routing_rules",
)


def _show(path: Path) -> dict[str, Any]:
    """Call ``gateway config show`` and return its JSON answer."""
    try:
        return _gw_show(path)
    except Exception as exc:  # noqa: BLE001 - gateway's own words
        raise MigrationError(f"cannot read {path} through the gateway: {exc}") from exc


def load_config(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read the gateway config and its derived ``references`` block.

    Raises:
        MigrationError: The gateway is unavailable, refused the read, or
            returned no document or reference records.
    """
    data = _show(path)
    document = data.get("document")
    if not isinstance(document, dict):
        raise MigrationError(f"the gateway returned no config document for {path}")
    references = data.get("references")
    if not isinstance(references, dict):
        raise MigrationError(f"the gateway returned no config references for {path}")
    for key in REFERENCE_KEYS:
        if not isinstance(references.get(key), dict):
            raise MigrationError(f"the gateway returned no {key} references for {path}")
    return document, references


def load_document(path: Path) -> dict[str, Any]:
    """Read the gateway config through the gateway itself.

    Raises:
        MigrationError: The gateway is unavailable or refused the read.
    """
    data = _show(path)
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
    # A new or replaced document must declare the current schema version, or
    # the gateway reads it as migration-pending and refuses the next write.  A
    # merge keeps the version the existing file already declares.
    if not merged:
        patch["config_version"] = CONFIG_VERSION
    # The gateway owns the listen address on a merge: an existing server
    # section is kept, and a document without one takes the legacy values.  A
    # forced replace starts from an empty skeleton, so it must carry them too.
    if isinstance(incoming.get("server"), dict) and (
        force or not existing.get("server")
    ):
        patch["server"] = dict(incoming["server"])
    if "extensions" in document:
        patch["extensions"] = document["extensions"]
    try:
        result = _gw_apply(patch, path, replace=force)
    except Exception as exc:  # noqa: BLE001 - gateway's own words
        raise MigrationError(f"cannot write {path} through the gateway: {exc}") from exc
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
    except (OSError, MigrationError):
        default = False
    if default:
        return "llm-rosetta-gateway"
    return f'llm-rosetta gateway serve --config "{path}"'


__all__ = [
    "EXTENSIONS",
    "LANES",
    "REFERENCE_KEYS",
    "MigrationError",
    "build_document",
    "default_config_path",
    "find_legacy",
    "load_config",
    "load_document",
    "load_legacy",
    "merge_document",
    "render",
    "start_command",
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
        if args.print:
            print(render(document, source=str(legacy_path)), end="")
            return 0
        destination = (
            Path(args.output).expanduser() if args.output else default_config_path()
        )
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
    "REFERENCE_KEYS",
    "MigrationError",
    "build_document",
    "build_parser",
    "default_config_path",
    "find_legacy",
    "load_config",
    "load_document",
    "load_legacy",
    "main",
    "render",
    "start_command",
]
