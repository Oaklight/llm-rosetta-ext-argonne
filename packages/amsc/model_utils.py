"""Shared model-list and model-string helpers for the AmSC MAG shims.

MAG names a model ``<base>[:<modifier>]...[@<provider>]``.  Its catalogue lists
one row per modifier-expanded id (``gpt-6-luna-high-flex@openai``) next to the
canonical one, and it includes the internal ``mag-bench-*`` endpoints, so the
raw list is more than 1,600 rows.  The list transforms below keep the rows an
operator can actually choose and drop the rest.  ``AMSC_PROVIDERS`` narrows
that list to the provider buckets the project can spend (``@cborg`` is always
kept); unset, empty or ``*`` lists every model.

MAG reads effort, service tier and compression from the *model string* (or the
``X-AmSC-MAG-*`` headers), never from the request body.  Measured 2026-12-11:
``reasoning_effort``, ``reasoning.effort``, ``output_config.effort``,
``thinking`` and ``service_tier`` in the body are all ignored.  The body
transforms below move those fields into the model string, which is the spelling
MAG honours.
"""

from __future__ import annotations

import os
import re
from typing import Any

#: The effort ladder MAG accepts (``Model Selection & Options``).
_EFFORT_MODIFIERS = frozenset(
    {"none", "minimal", "low", "medium", "high", "xhigh", "max"}
)

#: The service-tier modifier.  ``standard`` is the default and has no suffix.
_TIER_MODIFIERS = frozenset({"flex", "standard"})

#: The dashed spellings the catalogue uses for one expanded row.
_VARIANT_SUFFIX = re.compile(
    r"-(?:none|minimal|low|medium|high|xhigh|max|flex|compact|compressed)$"
)

#: A versioned Claude name without a provider cannot take an effort modifier.
#: See the MAG changelog, 2026-12-09: such a name returns 400
#: ``amsc_invalid_model_modifier``; the family alias (``claude-haiku``) is fine.
_VERSIONED_CLAUDE = re.compile(r"^claude-(?:fable|opus|sonnet|haiku)-\d+(?:-\d+)?$")


def _model_id(entry: dict[str, Any]) -> str:
    """Return one catalogue row's id, or an empty string."""
    value = entry.get("id")
    return value if isinstance(value, str) else ""


def _is_benchmark(model_id: str) -> bool:
    """Whether *model_id* is one of MAG's internal benchmark endpoints."""
    return model_id.startswith("mag-bench-")


def _is_embedding_entry(entry: dict[str, Any]) -> bool:
    """Whether *entry* belongs to the embeddings model type."""
    return entry.get("mode") == "embedding"


def _is_variant(model_id: str) -> bool:
    """Whether *model_id* is a modifier-expanded row of a canonical model."""
    base = model_id.partition("@")[0].partition(":")[0]
    return _VARIANT_SUFFIX.search(base) is not None


#: Environment variable that names the provider buckets the project can spend.
#: Empty, unset or ``*`` means no filter.
PROVIDERS_ENV = "AMSC_PROVIDERS"

#: The free provider, always kept when a filter is active.
FREE_PROVIDER = "cborg"


def providers_from_env() -> frozenset[str] | None:
    """Return the provider buckets named by ``AMSC_PROVIDERS``.

    The value is comma-separated, case-insensitive, and a leading ``@`` is
    accepted (``AMSC_PROVIDERS=@openai,@cborg``).  ``*`` or an empty value
    means "no filter".

    Returns:
        The allowed provider keys, or ``None`` when every provider is allowed.
    """
    raw = os.environ.get(PROVIDERS_ENV, "").strip()
    if not raw or raw == "*":
        return None
    names = {
        token.strip().lower().lstrip("@") for token in raw.split(",") if token.strip()
    }
    return frozenset(names) or None


def _qualified_providers(entries: list[dict[str, Any]]) -> dict[str, set[str]]:
    """Map each base model name to the providers the catalogue serves it on."""
    found: dict[str, set[str]] = {}
    for entry in entries:
        model_id = _model_id(entry)
        base, at, provider = model_id.rpartition("@")
        if not at or not base or not provider:
            continue
        found.setdefault(base, set()).add(provider)
    return found


def filter_entries(
    entries: list[dict[str, Any]], providers: frozenset[str] | None
) -> list[dict[str, Any]]:
    """Keep the rows a project with *providers* can actually be served.

    A qualified row is kept when its ``@provider`` is allowed.  The free
    ``@cborg`` provider is always allowed.  An unqualified alias is kept only
    when one of its provider-qualified siblings is allowed, so
    ``gpt-6-luna`` survives an ``openai`` filter but ``gemini-flash`` does not
    survive one without ``google``.

    Args:
        entries: Catalogue rows, each with ``id``.
        providers: The allowed provider keys, or ``None`` for no filter.

    Returns:
        The rows to keep; the same list object when *providers* is ``None``.
    """
    if providers is None:
        return entries
    allowed = set(providers) | {FREE_PROVIDER}
    siblings = _qualified_providers(entries)
    kept: list[dict[str, Any]] = []
    for entry in entries:
        model_id = _model_id(entry)
        base, at, provider = model_id.rpartition("@")
        if at:
            if provider in allowed:
                kept.append(entry)
        elif siblings.get(model_id, set()) & allowed:
            kept.append(entry)
    return kept


def _canonical(
    entries: list[dict[str, Any]],
    *,
    embeddings: bool,
    providers: frozenset[str] | None = None,
) -> list[str]:
    """Return the ids of one model type, without the expanded rows."""
    ids: list[str] = []
    for entry in filter_entries(entries, providers):
        model_id = _model_id(entry)
        if not model_id or _is_benchmark(model_id):
            continue
        if _is_embedding_entry(entry) != embeddings:
            continue
        if not embeddings and _is_variant(model_id):
            continue
        ids.append(model_id)
    return ids


def chat_model_list_transform(
    raw_entries: list[dict[str, Any]],
) -> tuple[list[str], dict[str, str]]:
    """Keep the canonical chat models of MAG's ``GET /v1/models``.

    Args:
        raw_entries: The catalogue rows, each with ``id`` and optionally
            ``mode``.

    Returns:
        ``(model_ids, upstream_map)``.  The map is always empty: MAG serves
        the id it lists, provider suffix included.
    """
    return _canonical(raw_entries, embeddings=False, providers=providers_from_env()), {}


def embeddings_model_list_transform(
    raw_entries: list[dict[str, Any]],
) -> tuple[list[str], dict[str, str]]:
    """Keep only the rows MAG marks ``mode: embedding``.

    The chat models and the embedding models share one catalogue, so the
    embeddings lane reads the same endpoint and filters by ``mode``.

    Args:
        raw_entries: The catalogue rows.

    Returns:
        ``(model_ids, upstream_map)``; the map is empty.
    """
    return _canonical(raw_entries, embeddings=True, providers=providers_from_env()), {}


def _split_model(model: str) -> tuple[str, list[str], str | None]:
    """Split a MAG model string into base name, modifiers and provider."""
    base, at, provider = model.rpartition("@")
    if not at:
        base, provider = model, None
    name, colon, modifiers = base.partition(":")
    return name, modifiers.split(":") if colon else [], provider


def _join_model(name: str, modifiers: list[str], provider: str | None) -> str:
    """Rebuild a MAG model string."""
    text = name + (":" + ":".join(modifiers) if modifiers else "")
    return text + (f"@{provider}" if provider is not None else "")


def _with_modifiers(
    model: Any, *, effort: str | None = None, flex: bool = False
) -> Any:
    """Add the effort and/or ``flex`` modifier to *model* when missing.

    A modifier the client already wrote in the model string wins: the docs put
    the model name above the header, and an explicit model string is the same
    statement in the other direction.

    Args:
        model: The request's ``model`` value, unchanged when it is not a
            non-empty string.
        effort: An effort level from MAG's ladder, or ``None``.
        flex: Whether to add the ``flex`` service-tier modifier.

    Returns:
        The model string with the modifiers, or *model* unchanged.
    """
    if not isinstance(model, str) or not model:
        return model
    name, modifiers, provider = _split_model(model)
    if (
        effort in _EFFORT_MODIFIERS
        and not any(modifier in _EFFORT_MODIFIERS for modifier in modifiers)
        and (provider is not None or not _VERSIONED_CLAUDE.match(name))
    ):
        modifiers.insert(0, effort)
    if flex and not any(modifier in _TIER_MODIFIERS for modifier in modifiers):
        modifiers.append("flex")
    return _join_model(name, modifiers, provider)


def _tier_is_flex(value: Any) -> bool:
    """Whether a request's ``service_tier`` asks for MAG's flex tier."""
    return isinstance(value, str) and value == "flex"


def apply_chat_modifiers(body: dict[str, Any]) -> dict[str, Any]:
    """Move Chat Completions effort and tier into the MAG model string.

    MAG ignores the body's ``reasoning_effort`` and ``service_tier`` (measured
    2026-12-11).  Both are removed after their intent is written into
    ``model``.

    Args:
        body: The upstream Chat Completions request body.

    Returns:
        The same body, with ``model`` carrying the modifiers.
    """
    effort = body.pop("reasoning_effort", None)
    tier = body.pop("service_tier", None)
    body["model"] = _with_modifiers(
        body.get("model"),
        effort=effort if isinstance(effort, str) else None,
        flex=_tier_is_flex(tier),
    )
    return body


def apply_responses_modifiers(body: dict[str, Any]) -> dict[str, Any]:
    """Move Responses effort and tier into the MAG model string.

    MAG accepts Codex's ``reasoning`` object but reports ``effort=default`` in
    ``X-AmSC-MAG-Applied`` (measured 2026-12-11).  The effort is therefore
    moved into ``model`` and the field is removed; other ``reasoning`` keys are
    kept.

    Args:
        body: The upstream Responses request body.

    Returns:
        The same body, with ``model`` carrying the modifiers.
    """
    effort: str | None = None
    reasoning = body.get("reasoning")
    if isinstance(reasoning, dict):
        value = reasoning.pop("effort", None)
        effort = value if isinstance(value, str) else None
        if not reasoning:
            body.pop("reasoning", None)
    tier = body.pop("service_tier", None)
    body["model"] = _with_modifiers(
        body.get("model"), effort=effort, flex=_tier_is_flex(tier)
    )
    return body


def apply_messages_modifiers(body: dict[str, Any]) -> dict[str, Any]:
    """Move Anthropic ``output_config.effort`` into the MAG model string.

    MAG ignores ``output_config.effort`` and ``thinking`` on the Messages
    surface (measured 2026-12-11); effort has to travel in the model string.
    ``thinking`` is left untouched because a Claude model served by amazon or
    google may still read it.

    Args:
        body: The upstream Messages request body.

    Returns:
        The same body, with ``model`` carrying the effort modifier.
    """
    effort: str | None = None
    output_config = body.get("output_config")
    if isinstance(output_config, dict):
        value = output_config.pop("effort", None)
        effort = value if isinstance(value, str) else None
        if not output_config:
            body.pop("output_config", None)
    body["model"] = _with_modifiers(body.get("model"), effort=effort)
    return body
