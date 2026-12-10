"""Shared model-list utilities for Argo provider shims."""

from __future__ import annotations

import re


def model_list_transform(
    raw_entries: list[dict],
) -> tuple[list[str], dict[str, str]]:
    """Transform raw Argo model entries into (display_names, upstream_map).

    Argo's ``/models`` endpoint returns entries where ``id`` is a
    human-readable name ("Claude Opus 5") and ``internal_id`` is the
    compact upstream ID ("claudeopus5").  This converts to slug-style
    display names suitable for gateway routing.

    When ``internal_id`` is absent (e.g. when the upstream is an
    argo-proxy instance that already returns ``argo:...`` style IDs),
    the entry is passed through as-is — no slug transformation or
    prefix is applied.

    Args:
        raw_entries: List of model dicts from the upstream ``/models``
            response, each containing at least an ``id`` key and
            optionally ``internal_id``.

    Returns:
        A ``(model_ids, upstream_map)`` tuple where *model_ids* is a
        list of display names and *upstream_map* maps each display
        name to its upstream internal ID (only for entries where the
        two differ).
    """
    model_ids: list[str] = []
    upstream_map: dict[str, str] = {}
    for m in raw_entries:
        raw_id = m.get("id", "")
        if not raw_id:
            continue
        internal_id = m.get("internal_id")
        if internal_id:
            slug = re.sub(r"[^a-z0-9.]+", "-", raw_id.lower()).strip("-.")
            if not slug:
                continue
            display = f"argo:{slug}"
            upstream_map[display] = internal_id
        else:
            display = raw_id
        model_ids.append(display)
    return model_ids, upstream_map


#: Internal Argo ids that denote embedding models.  The catalogue may also use
#: a display id containing ``embedding``; either form is enough to keep it.
_EMBEDDING_INTERNAL_IDS = frozenset({"ada", "ada002", "v3small", "v3large"})


def embeddings_model_list_transform(
    raw_entries: list[dict],
) -> tuple[list[str], dict[str, str]]:
    """Keep only the models served by Argo's embeddings lane.

    Argo's ``/models`` catalogue lists chat and embedding models together.
    Embedding entries use a display id such as ``text-embedding-3-small`` and
    an ``internal_id`` such as ``v3small``.  Filtering first keeps the admin
    picker from offering chat models on the ``/embeddings`` endpoint.

    Args:
        raw_entries: List of model dicts from the upstream ``/models``
            response, each containing an ``id`` and optionally an
            ``internal_id``.

    Returns:
        The same ``(model_ids, upstream_map)`` pair as
        :func:`model_list_transform`, restricted to embedding entries.
    """
    embeddings = [entry for entry in raw_entries if _is_embedding_entry(entry)]
    return model_list_transform(embeddings)


def _is_embedding_entry(entry: dict) -> bool:
    """Return whether one catalogue entry belongs to the embeddings lane."""
    raw_id = entry.get("id")
    internal_id = entry.get("internal_id")
    display = raw_id.lower() if isinstance(raw_id, str) else ""
    internal = internal_id.lower() if isinstance(internal_id, str) else ""
    return "embedding" in display or internal in _EMBEDDING_INTERNAL_IDS


def _owned_by(entry: dict) -> str:
    """Return the vendor Argo attributes one catalogue entry to."""
    value = entry.get("owned_by")
    return value.lower() if isinstance(value, str) else ""


def chat_model_list_transform(raw_entries: list[dict]) -> tuple[list[str], dict[str, str]]:
    """Return the Chat-completions lane's models.

    Argo serves OpenAI and Google models on ``/v1/chat/completions``; Claude
    is reached through ``/v1/messages`` instead, and embedding entries have
    their own lane.
    """
    return model_list_transform(
        [
            entry
            for entry in raw_entries
            if not _is_embedding_entry(entry) and _owned_by(entry) != "anthropic"
        ]
    )


def messages_model_list_transform(
    raw_entries: list[dict],
) -> tuple[list[str], dict[str, str]]:
    """Return the Messages lane's models: Anthropic Claude only."""
    return model_list_transform(
        [entry for entry in raw_entries if _owned_by(entry) == "anthropic"]
    )


def open_responses_model_list_transform(
    raw_entries: list[dict],
) -> tuple[list[str], dict[str, str]]:
    """Return the Responses lane's models: OpenAI only."""
    return model_list_transform(
        [
            entry
            for entry in raw_entries
            if _owned_by(entry) == "openai" and not _is_embedding_entry(entry)
        ]
    )
