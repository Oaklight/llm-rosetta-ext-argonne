"""Config I/O for the ``llm-rosetta alcf`` commands.

The gateway has one config at its ROOT (``<ROOT>/config.jsonc``); there is no
per-vendor file.  These helpers read that document, fold the ALCF providers and
models into it, and write it back.

Merging replaces only entries whose shim starts with ``alcf_``.  Another
vendor's providers, models, the gateway's ``server`` section and unknown
top-level keys are preserved; a model that belongs to another vendor is never
taken over.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

#: Every provider this extension owns declares a shim with this prefix.
SHIM_PREFIX = "alcf_"


class ConfigError(ValueError):
    """The gateway config cannot be read, merged, or written."""


def root() -> Path:
    """Return the gateway's one ROOT.

    ``llm_rosetta.api.paths`` owns the table from 0.14.0.dev57 on.  A core
    from before that release has no such name, so the same table is applied
    here with the standard library.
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
    """Return the gateway config these commands write and read."""
    return root() / "config.jsonc"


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
    """Read a gateway JSONC config.

    Raises:
        ConfigError: The file is not JSONC or is not an object.
    """
    try:
        document = json.loads(strip_jsonc(path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"cannot read {path} as JSONC: {exc}") from exc
    if not isinstance(document, dict):
        raise ConfigError(f"{path} is not a JSON object")
    return document


def owned(entry: Any) -> bool:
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
    """Return the ALCF-only view and what was left out.

    Returns:
        The subset, the names of foreign providers, and the number of models
        that mix owned and foreign providers (so they cannot be shown alone).
    """
    all_providers = document.get("providers")
    providers = {
        name: entry
        for name, entry in (all_providers or {}).items()
        if owned(entry)
    }
    foreign = [
        name for name, entry in (all_providers or {}).items() if not owned(entry)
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


def merge_document(
    existing: Mapping[str, Any], incoming: Mapping[str, Any]
) -> tuple[dict[str, Any], list[str]]:
    """Fold the ALCF entries into an existing gateway config.

    Returns:
        The merged document and the model names that were kept because they
        belong to another vendor.

    Raises:
        ConfigError: A provider name collides with another vendor's entry or a
            section has the wrong shape.
    """
    document = dict(existing)
    old_providers = document.get("providers")
    if old_providers is None:
        old_providers = {}
    if not isinstance(old_providers, dict):
        raise ConfigError("the existing config has a non-object 'providers'")
    old_models = document.get("models")
    if old_models is None:
        old_models = {}
    if not isinstance(old_models, dict):
        raise ConfigError("the existing config has a non-object 'models'")

    wanted = incoming.get("providers") or {}
    for name, entry in wanted.items():
        current = old_providers.get(name)
        if current is not None and not owned(current):
            raise ConfigError(
                f"provider {name!r} already belongs to another vendor; "
                "rename it or remove it first"
            )
    providers = dict(old_providers)
    providers.update(wanted)
    document["providers"] = providers

    owned_names = {name for name, entry in providers.items() if owned(entry)}
    models = dict(old_models)
    skipped: list[str] = []
    for name, value in (incoming.get("models") or {}).items():
        current = models.get(name)
        if current is not None:
            referenced = _model_providers(current)
            if referenced and not all(ref in owned_names for ref in referenced):
                skipped.append(name)
                continue
        models[name] = value
    document["models"] = models

    extra = incoming.get("extensions")
    if isinstance(extra, dict):
        current_extensions = document.get("extensions")
        if not isinstance(current_extensions, dict):
            current_extensions = {}
        merged = dict(current_extensions)
        for key, value in extra.items():
            if isinstance(merged.get(key), list) and isinstance(value, list):
                merged[key] = merged[key] + [
                    item for item in value if item not in merged[key]
                ]
            elif key not in merged:
                merged[key] = value
        document["extensions"] = merged

    if "server" not in document and "server" in incoming:
        document["server"] = incoming["server"]
    return document, skipped


def render(
    document: Mapping[str, Any],
    *,
    source: str,
    generator: str = "llm-rosetta alcf init",
) -> str:
    """Render *document* as a JSONC file with a short header."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    header = [
        f"// Generated by `{generator}`.",
        f"//   source:    {source}",
        f"//   generated: {stamp}",
        "//",
        "// `extensions.install` asks the gateway to fetch the ALCF shims from",
        "// https://github.com/Oaklight/llm-rosetta-ext-argonne on start.",
        "// Sign in once with `llm-rosetta alcf login`; the Globus grant serves",
        "// every cluster.",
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
        raise ConfigError(f"cannot write {path}: {exc}") from exc
    return True


def write_document(
    path: Path,
    incoming: Mapping[str, Any],
    *,
    source: str,
    generator: str = "llm-rosetta alcf init",
    force: bool = False,
) -> tuple[bool, list[str]]:
    """Write *incoming*, merging into an existing config unless *force*.

    Returns:
        ``(merged, skipped_models)``: whether an existing file was merged
        into, and the model names kept because another vendor owns them.

    Raises:
        ConfigError: The existing file cannot be read or the result cannot be
            written.
    """
    merged = path.exists() and not force
    skipped: list[str] = []
    if merged:
        document, skipped = merge_document(load_document(path), incoming)
    else:
        document = dict(incoming)
    write(path, render(document, source=source, generator=generator), force=True)
    return merged, skipped
