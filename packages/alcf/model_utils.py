"""Shared model-list utilities for ALCF provider shims.

ALCF's ``/resource_server/{cluster}/models`` endpoint returns a bare
JSON array of model objects (not wrapped in ``{data: [...]}``) and may
include models from multiple frameworks.  Each cluster shim filters
by its target framework.  The federated lane filters by advertised API
protocol instead: see :func:`make_federated_model_list_transform`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

ModelListTransform = Callable[[list[dict[str, Any]]], tuple[list[str], dict[str, str]]]


def make_alcf_model_list_transform(
    framework: str,
) -> ModelListTransform:
    """Return a model_list_transform that filters by *framework*.

    Args:
        framework: Only include models whose ``framework`` field matches
            this value (e.g. ``"vllm"``, ``"api"``).
    """

    def model_list_transform(
        raw_entries: list[dict[str, Any]],
    ) -> tuple[list[str], dict[str, str]]:
        ids: list[str] = []
        for m in raw_entries:
            fw = m.get("framework", "")
            if fw != framework:
                continue
            model_id = m.get("id", "")
            if model_id:
                ids.append(model_id)
        # No upstream ID remapping — ALCF model IDs are used as-is
        return ids, {}

    return model_list_transform


def make_federated_model_list_transform() -> ModelListTransform:
    """Return the model-list transform for the federated lane.

    The federated ``/models`` payload is an OpenAI-style envelope whose
    ``data`` mixes chat models with embeddings, triton-rpc services and
    segmentation models.  The chat lane can only serve entries whose
    ``api_protocols`` advertise ``chat_completions`` (or ``messages`` /
    ``responses``); the rest are dropped.  Entries with no capability
    metadata are kept (the endpoint always sends it today; if it ever stops,
    hiding every model would be worse than listing a few that refuse).
    Order is preserved so the catalogue reads the way the endpoint publishes
    it.
    """

    chat_protocols = {"chat_completions", "messages", "responses"}

    def model_list_transform(
        raw_entries: list[dict[str, Any]],
    ) -> tuple[list[str], dict[str, str]]:
        ids: list[str] = []
        for entry in raw_entries:
            capabilities = entry.get("capabilities") or {}
            protocols = capabilities.get("api_protocols")
            if isinstance(protocols, list):
                if not any(p in chat_protocols for p in protocols):
                    continue
            model_id = entry.get("id", "")
            if model_id:
                ids.append(model_id)
        # No upstream ID remapping - the federated lane routes by model id.
        return ids, {}

    return model_list_transform


#: Models on any ALCF lane whose reasoning ladder is exactly low/high/max.
#: Everything else is rejected upstream with a 400; the core clamp is a
#: contiguous window, so these need snapping.
NEMOCHONK_EFFORT_MODELS = frozenset({"nemochonk-flash", "nemochonk-nano"})

_SNAP_UP = {
    "none": "low",
    "minimal": "low",
    "low": "low",
    "medium": "high",
    "high": "high",
    "xhigh": "max",
    "max": "max",
}


def model_matches(model: Any, names: frozenset = NEMOCHONK_EFFORT_MODELS) -> bool:
    """True when *model* (with or without a provider prefix) is one of *names*."""
    if not isinstance(model, str):
        return False
    lowered = model.lower()
    tail = lowered.rsplit("/", 1)[-1]
    return lowered in names or tail in names


def snap_nemochonk_effort(ir: dict[str, Any], _ctx: Any = None) -> dict[str, Any]:
    """IR transform: snap ``reasoning.effort`` onto low/high/max for NemoChonk."""
    reasoning = ir.get("reasoning")
    if not isinstance(reasoning, dict):
        return ir
    if not model_matches(ir.get("model")):
        return ir
    effort = reasoning.get("effort")
    if not isinstance(effort, str):
        return ir
    snapped = _SNAP_UP.get(effort.lower())
    if snapped is None or snapped == effort:
        return ir
    return {**ir, "reasoning": {**reasoning, "effort": snapped}}


def clamp_nemochonk_effort(body: dict[str, Any]) -> dict[str, Any]:
    """Body transform: re-snap a raw ``reasoning_effort`` on the wire.

    Backstop for callers that set the field directly or where the IR did not
    carry one: NemoChonk rejects anything outside low/high/max with a 400.
    """
    if not model_matches(body.get("model")):
        return body
    effort = body.get("reasoning_effort")
    if not isinstance(effort, str):
        return body
    snapped = _SNAP_UP.get(effort.lower())
    if snapped is None or snapped == effort:
        return body
    return {**body, "reasoning_effort": snapped}


def rename_reasoning_field(body: dict[str, Any]) -> dict[str, Any]:
    """Rename ``reasoning`` to ``reasoning_content`` on message and delta."""

    choices = body.get("choices")
    if not isinstance(choices, list):
        return body
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        for holder_key in ("message", "delta"):
            holder = choice.get(holder_key)
            if not isinstance(holder, dict):
                continue
            if "reasoning" in holder and "reasoning_content" not in holder:
                holder["reasoning_content"] = holder.pop("reasoning")
    return body
