"""``llm-rosetta argo config``: show, locate or edit the Argo part.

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
SHIM_PREFIX = "argo--"


def build_parser() -> argparse.ArgumentParser:
    """Return the command's parser."""
    parser = argparse.ArgumentParser(
        prog="llm-rosetta argo config",
        description=(
            "Show or edit only the Argo providers and models of a gateway "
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
        help="print the path and the Argo subset (the default)",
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


def _reference_models(references: dict[str, Any]) -> list[str]:
    """Return every model named by the gateway's ``references`` block."""
    names: list[str] = []

    def add(name: Any) -> None:
        if isinstance(name, str) and name not in names:
            names.append(name)

    for key in ("model_to_providers", "model_lanes", "routing_rules"):
        mapping = references.get(key)
        if isinstance(mapping, dict):
            for name in mapping:
                add(name)
    by_provider = references.get("provider_to_models")
    if isinstance(by_provider, dict):
        for models in by_provider.values():
            if isinstance(models, list):
                for name in models:
                    add(name)
    return names


def _referenced_providers(references: dict[str, Any], model: str) -> list[str]:
    """Return every provider *model* names, lanes and routing rules included."""
    names: list[str] = []

    def add(provider: Any) -> None:
        if isinstance(provider, str) and provider and provider not in names:
            names.append(provider)

    providers = references.get("model_to_providers")
    if isinstance(providers, dict):
        for provider in providers.get(model) or []:
            add(provider)
    lanes = references.get("model_lanes")
    if isinstance(lanes, dict):
        for lane in lanes.get(model) or []:
            if isinstance(lane, dict):
                add(lane.get("provider"))
    rules = references.get("routing_rules")
    if isinstance(rules, dict):
        for rule in rules.get(model) or []:
            if isinstance(rule, dict):
                add(rule.get("provider"))
    return names


def _document_models(document: dict[str, Any]) -> dict[str, Any]:
    """Return every model entry the document declares, unified keys last."""
    models: dict[str, Any] = {}
    for key, section in document.items():
        if (
            isinstance(key, str)
            and key.endswith("_models")
            and isinstance(section, dict)
        ):
            models.update(section)
    unified = document.get("models")
    if isinstance(unified, dict):
        models.update(unified)
    return models


def subset(
    document: dict[str, Any], references: dict[str, Any]
) -> tuple[dict[str, Any], list[str], int]:
    """Return the Argo-only view and what was left out.

    The gateway's ``references`` block is the authority on what each model
    references: it covers every lane shape (including ``upstream_model``) and
    every ``routing.rules`` target, so no second reference parser lives here.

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
    entries = _document_models(document)
    models: dict[str, Any] = {}
    mixed = 0
    for name in _reference_models(references):
        referenced = _referenced_providers(references, name)
        if not referenced or name not in entries:
            continue
        if all(provider in providers for provider in referenced):
            models[name] = entries[name]
        elif any(provider in providers for provider in referenced):
            mixed += 1

    view: dict[str, Any] = {
        "config_version": document.get("config_version", _migrate.CONFIG_VERSION),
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
    """Print, locate or edit the Argo part of a gateway config."""
    args = build_parser().parse_args(argv)
    try:
        path = _path(args)
    except _migrate.MigrationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.path:
        print(path)
        return 0 if path.is_file() else 2

    if not path.is_file():
        print(
            f"no config at {path}; create one with:\n"
            "  llm-rosetta argo init\n"
            "or migrate an old deployment with:\n"
            "  llm-rosetta argo migrate [legacy-config.yaml]",
        )
        return 2

    try:
        document, references = _migrate.load_config(path)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    view, foreign, mixed = subset(document, references)

    if args.edit:
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
        return subprocess.call([editor, str(path)])

    print(f"# {path}")
    notes = [
        f"// argo view: {len(view['providers'])} provider(s), "
        f"{len(view['models'])} model(s)"
    ]
    if foreign:
        notes.append(f"// {len(foreign)} other provider(s) are not shown")
    if mixed:
        notes.append(
            f"// {mixed} model(s) mixing Argo and other providers are not shown"
        )
    for note in notes:
        print(note)
    print(json.dumps(view, indent=2))
    return 0


__all__ = ["SHIM_PREFIX", "build_parser", "load_document", "main", "subset"]
