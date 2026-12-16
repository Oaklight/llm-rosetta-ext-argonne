"""Config helpers for the ``llm-rosetta alcf`` commands.

The gateway owns ``config.jsonc``: this module never reads or writes that file.
Reads go through ``llm-rosetta gateway config show --json`` and writes through
``llm-rosetta gateway config apply --json`` (patch merge, whole-batch
validation, the config lock and the atomic write are the gateway's), both via
:mod:`llm_rosetta_ext.alcf.gateway`.

What stays here is the ALCF-specific logic: which entries this extension owns
(shim prefix ``alcf_``), the subset view, and the merge rules that keep another
vendor's providers and models untouched.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .gateway import config_apply as _gw_apply
from .gateway import config_schema_version as _gw_version
from .gateway import config_show as _gw_show
from .gateway import paths as _gw_paths

#: Every provider this extension owns declares a shim with this prefix.
SHIM_PREFIX = "alcf_"


class ConfigError(ValueError):
    """The gateway config cannot be read, merged, or written."""


def default_config_path() -> Path:
    """Return the config path the gateway resolves for this host."""
    try:
        data = _gw_paths()
    except Exception as exc:  # noqa: BLE001 - gateway's own words
        raise ConfigError(f"cannot resolve the gateway config path: {exc}") from exc
    paths = data.get("paths") if isinstance(data, dict) else None
    config = paths.get("config") if isinstance(paths, dict) else None
    if not isinstance(config, str) or not config:
        raise ConfigError("the gateway did not report paths.config")
    return Path(config)


def load_show(path: Path) -> dict[str, Any]:
    """Read the gateway config and its derived references through the gateway.

    Raises:
        ConfigError: The gateway is unavailable or refused the read.
    """
    try:
        data = _gw_show(path)
    except Exception as exc:  # noqa: BLE001 - gateway's own words
        raise ConfigError(f"cannot read {path} through the gateway: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("document"), dict):
        raise ConfigError(f"the gateway did not return a config document for {path}")
    return data


def load_document(path: Path) -> dict[str, Any]:
    """Read the gateway config document through the gateway itself.

    Raises:
        ConfigError: The gateway is unavailable or refused the read.
    """
    return load_show(path)["document"]


def owned(entry: Any) -> bool:
    """Whether a provider entry is served by one of this extension's shims."""
    if not isinstance(entry, dict):
        return False
    declared = entry.get("shim") or entry.get("type") or ""
    return isinstance(declared, str) and declared.startswith(SHIM_PREFIX)


def _model_references(references: Mapping[str, Any]) -> Mapping[str, list[str]]:
    """Return the gateway's ``model_to_providers`` mapping."""
    model_to_providers = references.get("model_to_providers")
    if not isinstance(model_to_providers, Mapping):
        raise ConfigError("the gateway did not return model_to_providers")
    return model_to_providers


def _show_parts(
    show: Mapping[str, Any], references: Mapping[str, Any] | None
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    """Unpack a ``gateway config show --json`` object or a document + refs."""
    document = show.get("document")
    if isinstance(document, Mapping):
        if references is None:
            references = show.get("references")
        return document, references if isinstance(references, Mapping) else {}
    return show, references if isinstance(references, Mapping) else {}


def subset(
    show: Mapping[str, Any], references: Mapping[str, Any] | None = None
) -> tuple[dict[str, Any], list[str], int]:
    """Return the ALCF-only view and what was left out.

    *show* is the object ``gateway config show --json`` prints.  The model
    references come from its ``references`` block, so lanes with
    ``upstream_model`` and ``routing.rules`` targets count toward ownership.

    Returns:
        The subset, the names of foreign providers, and the number of models
        that mix owned and foreign providers (so they cannot be shown alone).
    """
    document, references = _show_parts(show, references)
    model_to_providers = _model_references(references)
    all_providers = document.get("providers")
    providers = {
        name: entry for name, entry in (all_providers or {}).items() if owned(entry)
    }
    foreign = [
        name for name, entry in (all_providers or {}).items() if not owned(entry)
    ]
    models: dict[str, Any] = {}
    mixed = 0
    for name, value in (document.get("models") or {}).items():
        referenced = model_to_providers.get(name) or []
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
    existing: Mapping[str, Any],
    incoming: Mapping[str, Any],
    references: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Fold the ALCF entries into an existing gateway config.

    *existing* may be the ``gateway config show --json`` object (whose
    ``references`` decide which existing models another vendor owns) or a
    bare document with *references* supplied separately.

    Returns:
        The merged document and the model names that were kept because they
        belong to another vendor.

    Raises:
        ConfigError: A provider name collides with another vendor's entry, a
            section has the wrong shape, or an existing model would be
            overwritten without the gateway's ``model_to_providers`` mapping.
    """
    existing_document, references = _show_parts(existing, references)
    document = dict(existing_document)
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
    model_to_providers: Mapping[str, list[str]] | None = None
    for name, value in (incoming.get("models") or {}).items():
        current = models.get(name)
        if current is not None:
            if model_to_providers is None:
                model_to_providers = _model_references(references)
            referenced = model_to_providers.get(name) or []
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


def write_document(
    path: Path,
    incoming: Mapping[str, Any],
    *,
    source: str,
    generator: str = "llm-rosetta alcf init",
    force: bool = False,
) -> tuple[bool, list[str]]:
    """Apply *incoming* to the gateway config through the gateway.

    With *force* the ALCF entries replace the extension's own ones outright;
    otherwise the merge rules of :func:`merge_document` decide what may be
    written, and the patch that follows is sent to
    ``gateway config apply --json``.  The patch carries the gateway's current
    ``config_version`` when creating or replacing a file and preserves the
    existing document's version when merging.

    Returns:
        ``(merged, skipped_models)``: whether an existing document was merged
        into, and the model names kept because another vendor owns them.

    Raises:
        ConfigError: The gateway refused the patch (validation, conflict) or
            is unavailable.
    """
    merged = path.exists() and not force
    skipped: list[str] = []
    patch_version: Any = None
    if merged:
        show = load_show(path)
        existing = show["document"]
        document, skipped = merge_document(show, incoming)
        patch_version = existing.get("config_version")
    else:
        document = dict(incoming)
    # The patch names only this extension's own entries: another vendor's
    # entry is never rewritten just because it sat in the same document, and
    # a model kept as foreign-owned is not sent back to be overwritten.
    patch: dict[str, Any] = {}
    incoming_providers = incoming.get("providers")
    if isinstance(incoming_providers, Mapping):
        patch["providers"] = dict(incoming_providers)
    incoming_models = incoming.get("models")
    if isinstance(incoming_models, Mapping):
        skipped_names = set(skipped)
        patch["models"] = {
            name: value
            for name, value in incoming_models.items()
            if name not in skipped_names
        }
    if isinstance(patch_version, int) and not isinstance(patch_version, bool):
        patch["config_version"] = patch_version
    else:
        try:
            patch["config_version"] = _gw_version()
        except (RuntimeError, OSError) as exc:
            raise ConfigError(
                f"cannot determine the gateway config version: {exc}"
            ) from exc
    if "extensions" in document:
        # Lists are replaced whole by a patch, so the merged union is sent.
        patch["extensions"] = document["extensions"]
    try:
        result = _gw_apply(patch, path, replace=force)
    except (RuntimeError, OSError) as exc:
        raise ConfigError(f"cannot write {path} through the gateway: {exc}") from exc
    if not result.get("ok"):
        errors = result.get("errors") or [str(result.get("error") or "apply failed")]
        raise ConfigError("; ".join(errors))
    return merged, skipped
