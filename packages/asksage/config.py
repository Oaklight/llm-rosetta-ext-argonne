"""``llm-rosetta asksage config``: show, locate or edit the AskSage part.

The gateway config can hold many vendors.  These commands are confined to the
providers whose shim belongs to this extension and to the models that use only
those providers:

* ``--show`` prints that subset, never the whole file;
* ``--edit`` opens the ROOT ``config.jsonc`` in ``$EDITOR``.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import migrate as _migrate

#: Every provider this extension owns declares one of these shims.
SHIM_PREFIX = "asksage--"


def build_parser() -> argparse.ArgumentParser:
    """Return the command's parser."""
    parser = argparse.ArgumentParser(
        prog="llm-rosetta asksage config",
        description=(
            "Show or edit only the AskSage providers and models of a gateway "
            "config. Other providers in the same file are never shown or "
            "edited."
        ),
    )
    parser.add_argument(
        "config",
        nargs="?",
        help="config path (default: <ROOT>/config.jsonc)",
    )
    parser.add_argument("--path", action="store_true", help="print the path and exit")
    parser.add_argument(
        "--show",
        action="store_true",
        help="print the path and the AskSage subset (the default)",
    )
    parser.add_argument(
        "--edit", action="store_true", help="open the document in $EDITOR"
    )
    return parser


def _path(args: argparse.Namespace) -> Path:
    return (
        Path(args.config).expanduser()
        if args.config
        else _migrate.default_config_path()
    )


# The gateway config reader is shared with ``migrate``: there is one config file.
load_document = _migrate.load_document


def _owned(entry: Any) -> bool:
    """Whether a provider entry is served by one of this extension's shims."""
    if not isinstance(entry, dict):
        return False
    declared = entry.get("shim") or entry.get("type") or ""
    return isinstance(declared, str) and declared.startswith(SHIM_PREFIX)


def _model_providers(value: Any) -> list[str]:
    """Return the provider names a model entry references."""
    if isinstance(value, str):
        return [value]
    if not isinstance(value, dict):
        return []
    single = value.get("provider")
    if isinstance(single, str):
        return [single]
    lanes = value.get("providers")
    if isinstance(lanes, list):
        return [
            lane["name"]
            for lane in lanes
            if isinstance(lane, dict) and isinstance(lane.get("name"), str)
        ]
    return []


def subset(document: dict[str, Any]) -> tuple[dict[str, Any], list[str], int]:
    """Return the AskSage-only view and what was left out.

    Returns:
        The subset, the names of foreign providers, and the number of models
        that mix owned and foreign providers (so they cannot be shown alone).
    """
    all_providers = document.get("providers")
    providers = {
        name: entry for name, entry in (all_providers or {}).items() if _owned(entry)
    }
    foreign = [
        name for name, entry in (all_providers or {}).items() if not _owned(entry)
    ]
    models: dict[str, Any] = {}
    mixed = 0
    for name, value in (document.get("models") or {}).items():
        referenced = _model_providers(value)
        if not referenced:
            continue
        if all(provider in providers for provider in referenced):
            models[name] = value
        elif any(provider in providers for provider in referenced):
            mixed += 1

    view: dict[str, Any] = {
        "config_version": document.get("config_version", 1),
        "providers": providers,
        "models": models,
    }
    server = document.get("server")
    if isinstance(server, dict):
        kept = {
            key: value
            for key, value in server.items()
            if key not in ("host", "port", "socket")
        }
        if kept:
            view["server"] = kept
    if "extensions" in document:
        view["extensions"] = document["extensions"]
    return view, foreign, mixed


def main(argv: Sequence[str] | None = None) -> int:
    """Print, locate or edit the AskSage part of a gateway config."""
    args = build_parser().parse_args(argv)
    path = _path(args)

    if args.path:
        print(path)
        return 0 if path.is_file() else 2

    if not path.is_file():
        print(
            f"no config at {path}; create one with:\n"
            "  llm-rosetta asksage init\n"
            "or migrate an old deployment with:\n"
            "  llm-rosetta asksage migrate [legacy-config.yaml]",
        )
        return 2

    try:
        document = load_document(path)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    view, foreign, mixed = subset(document)

    if args.edit:
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
        return subprocess.call([editor, str(path)])

    print(f"# {path}")
    notes = [
        f"// asksage view: {len(view['providers'])} provider(s), "
        f"{len(view['models'])} model(s)"
    ]
    if foreign:
        notes.append(f"// {len(foreign)} other provider(s) are not shown")
    if mixed:
        notes.append(
            f"// {mixed} model(s) mixing AskSage and other providers are not shown"
        )
    for note in notes:
        print(note)
    print(json.dumps(view, indent=2))
    return 0


__all__ = ["SHIM_PREFIX", "build_parser", "load_document", "main", "subset"]
