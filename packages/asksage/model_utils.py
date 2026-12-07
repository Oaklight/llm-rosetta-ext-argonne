"""Shared model-list helpers for the AskSage provider shims.

AskSage exposes its enriched model catalogue at
``GET /server/get-models?format=full``.  The catalogue carries every lane's
models together, so a shim filters the entries it can serve.

The Google lane has no ``GET /v1beta/models`` endpoint, and the embeddings
lane has no model-listing endpoint of its own.  Both use the native catalogue
instead of the format defaults.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

#: The enriched model catalogue, including ``vendor`` and ``capabilities``.
MODEL_CATALOG_PATH = "https://api.asksage.anl.gov/server/get-models?format=full"

#: AskSage documents these embedding model ids.  The native catalogue does not
#: currently include embedding models, so they are the baseline the picker
#: always offers.  Any embedding model a future catalogue adds is appended.
EMBEDDING_MODEL_IDS = (
    "text-embedding-3-small",
    "text-embedding-3-large",
    "text-embedding-ada-002",
)

#: AskSage prefixes the Gemini ids it returns from the native catalogue.
GOOGLE_GENERATE_PREFIX = "google-gemini-"


def _entry_id(entry: Mapping[str, Any]) -> str:
    """Return an entry's model id, or ``""`` when it has none."""
    value = entry.get("id")
    return value if isinstance(value, str) else ""


def google_generate_model_list_transform(
    entries: list[dict[str, Any]],
) -> tuple[list[str], dict[str, str]]:
    """Keep the Gemini models served by the Google ``generateContent`` lane.

    The native catalogue marks the models' vendor.  It also includes Google
    Vertex-hosted Claude and Veo models, which this lane does not serve, so
    only ``google-gemini-*`` ids are kept.  A legacy catalogue without the
    ``vendor`` field is accepted when the id carries the Gemini prefix.

    Args:
        entries: The ``data`` array of ``GET /server/get-models?format=full``.

    Returns:
        ``(model_ids, upstream_map)``.  The ids the lane accepts are used
        unchanged, so the map is empty.
    """
    ids: list[str] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        model_id = _entry_id(entry)
        if not model_id.startswith(GOOGLE_GENERATE_PREFIX):
            continue
        vendor = entry.get("vendor")
        if isinstance(vendor, str) and vendor != "Google":
            continue
        ids.append(model_id)
    return ids, {}


def embeddings_model_list_transform(
    entries: list[dict[str, Any]],
) -> tuple[list[str], dict[str, str]]:
    """Return the embedding models AskSage accepts.

    The native catalogue has no embedding entries today, so the documented
    ids are always present.  Entries that a later catalogue adds with an
    ``embedding`` id are appended rather than replacing that baseline.

    Args:
        entries: The ``data`` array of ``GET /server/get-models?format=full``.

    Returns:
        ``(model_ids, upstream_map)``.  AskSage uses the ids unchanged, so the
        map is empty.
    """
    ids = list(EMBEDDING_MODEL_IDS)
    seen = set(ids)
    for entry in _iter_entries(entries):
        model_id = _entry_id(entry)
        if not model_id or model_id in seen:
            continue
        if "embedding" not in model_id.lower():
            continue
        ids.append(model_id)
        seen.add(model_id)
    return ids, {}


def _iter_entries(entries: Iterable[dict[str, Any]]) -> Iterable[Mapping[str, Any]]:
    """Yield the mapping entries of a catalogue payload."""
    for entry in entries:
        if isinstance(entry, Mapping):
            yield entry
