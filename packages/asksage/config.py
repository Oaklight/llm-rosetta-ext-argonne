"""``llm-rosetta asksage config``: show, locate or edit the AskSage part.

The gateway config can hold many vendors.  These commands are confined to the
providers whose shim belongs to this extension and to the models that use only
those providers:

* ``--show`` prints that subset, never the whole file;
* ``--edit`` opens the ROOT ``config.jsonc`` in ``$EDITOR``.

Both the document and its reference graph come from the gateway's
``gateway config show --json`` output, so lanes, upstream overrides and
routing rules are classified the same way the gateway routes them.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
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
    return isinstance(declared, str) and declared.startswith((SHIM_PREFIX, "asksage_query--"))


def _clean_providers(value: Any) -> list[str]:
    """Return the non-empty provider names in a reference list."""
    if not isinstance(value, list):
        return []
    return [name for name in value if isinstance(name, str) and name]


def _model_references(references: Mapping[str, Any], model: str) -> list[str]:
    """Return the providers the gateway references attribute to *model*.

    ``model_to_providers`` is the gateway's merged view of lanes and
    ``routing.rules`` targets.  When only the structured members are present,
    they are read directly so the same model classification still works.
    """
    by_model = references.get("model_to_providers")
    if isinstance(by_model, Mapping) and model in by_model:
        return _clean_providers(by_model.get(model))

    names: list[str] = []
    lanes = references.get("model_lanes")
    if isinstance(lanes, Mapping):
        for lane in lanes.get(model) or []:
            if isinstance(lane, Mapping):
                name = lane.get("provider")
                if isinstance(name, str) and name and name not in names:
                    names.append(name)
    rules = references.get("routing_rules")
    if isinstance(rules, Mapping):
        for rule in rules.get(model) or []:
            if isinstance(rule, Mapping):
                name = rule.get("provider")
                if isinstance(name, str) and name and name not in names:
                    names.append(name)
    if names:
        return names

    by_provider = references.get("provider_to_models")
    if isinstance(by_provider, Mapping):
        for provider, models in by_provider.items():
            if (
                isinstance(provider, str)
                and isinstance(models, list)
                and model in models
            ):
                names.append(provider)
    return names


def subset(
    document: Mapping[str, Any],
    references: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str], int]:
    """Return the AskSage-only view and what was left out.

    Args:
        document: The raw gateway config document, or a full
            ``gateway config show --json`` payload.
        references: The payload's ``references`` block.  Optional when
            *document* is a full show payload.

    Returns:
        The subset, the names of foreign providers, and the number of models
        that mix owned and foreign providers (so they cannot be shown alone).

    Raises:
        ValueError: No gateway ``references`` block is available.
    """
    if references is None:
        shown_document = document.get("document")
        shown_references = document.get("references")
        if isinstance(shown_document, Mapping) and isinstance(
            shown_references, Mapping
        ):
            document = shown_document
            references = shown_references
    if not isinstance(references, Mapping):
        raise ValueError("the gateway's references block is required for the subset")

    all_providers = document.get("providers")
    provider_items = all_providers.items() if isinstance(all_providers, Mapping) else ()
    providers = {name: entry for name, entry in provider_items if _owned(entry)}
    foreign = [name for name, entry in provider_items if not _owned(entry)]

    all_models = document.get("models")
    model_items = all_models.items() if isinstance(all_models, Mapping) else ()
    models: dict[str, Any] = {}
    mixed = 0
    for name, value in model_items:
        referenced = _model_references(references, name)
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
    if isinstance(server, Mapping):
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
            "  llm-rosetta asksage init\n"
            "or migrate an old deployment with:\n"
            "  llm-rosetta asksage migrate [legacy-config.yaml]",
        )
        return 2

    try:
        shown = _migrate.load_show(path)
        document = shown.get("document")
        references = shown.get("references")
        if not isinstance(document, Mapping):
            raise _migrate.MigrationError(
                f"the gateway returned no config document for {path}"
            )
        if not isinstance(references, Mapping):
            raise _migrate.MigrationError(
                f"the gateway returned no config references for {path}; "
                "llm-rosetta-gateway >= 0.14.1.dev3 is required"
            )
        view, foreign, mixed = subset(document, references)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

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
