"""ALCF federated lane (``inference-api.alcf.anl.gov/api/federated/v1``).

One OpenAI-shaped endpoint in front of every ALCF cluster.  The vLLM fleet
behind it renames the reasoning channel to ``reasoning`` (same as the
per-cluster lanes), so the converter's ``reasoning_content`` is restored
here.

NemoChonk (and any other model here whose ladder is the non-contiguous
``low, high, max``) rejects the in-between rungs with a 400, and the core
clamp is a contiguous ``[low, max]`` window.  Two transforms close that gap:

* ``snap_nemochonk_effort`` rewrites the IR's effort before it is serialized
  (``medium`` and friends round *up*, matching how a caller that asked for
  "more thinking" would pick);
* ``clamp_nemochonk_effort`` rewrites the serialized body afterwards as a
  backstop for callers that send ``reasoning_effort`` straight through.
"""

from __future__ import annotations

from typing import Any

from ...model_utils import make_federated_model_list_transform
from llm_rosetta.contracts.transform import (
    NamedIRTransform,
    NamedTransform,
    default_tool_description,
    default_message_field,
    hoist_late_system_messages,
    replace_message_field,
    rewrite_harmony_tool_calls,
)

#: Models on the federated lane whose ladder is exactly low/high/max.
NONCONTIGUOUS_EFFORT_MODELS = frozenset({"nemochonk-flash", "nemochonk-nano"})

_SNAP_UP = {
    "none": "low",
    "minimal": "low",
    "low": "low",
    "medium": "high",
    "high": "high",
    "xhigh": "max",
    "max": "max",
}


def _model_matches(model: Any, names: frozenset[str]) -> bool:
    if not isinstance(model, str):
        return False
    tail = model.rsplit("/", 1)[-1].lower()
    return any(tail == name or model.lower() == name for name in names)


def _snap_nemochonk_effort(ir: dict[str, Any], _ctx: Any) -> dict[str, Any]:
    """Snap IR reasoning effort onto the NemoChonk low/high/max ladder.

    Args:
        ir: The IR request mapping.
        _ctx: The transform context, unused.

    Returns:
        The IR request, with ``reasoning.effort`` snapped upward when the
        model is a NemoChonk preview.
    """
    reasoning = ir.get("reasoning")
    if not isinstance(reasoning, dict):
        return ir
    if not _model_matches(ir.get("model"), NONCONTIGUOUS_EFFORT_MODELS):
        return ir
    effort = reasoning.get("effort")
    if not isinstance(effort, str):
        return ir
    snapped = _SNAP_UP.get(effort.lower())
    if snapped is None or snapped == effort:
        return ir
    return {**ir, "reasoning": {**reasoning, "effort": snapped}}


def _clamp_body_effort(body: dict[str, Any]) -> dict[str, Any]:
    """Clamp a raw ``reasoning_effort`` on the wire to the model's ladder.

    Backstop for requests that set the field directly (or where the IR did not
    carry one): anything outside low/high/max for a NemoChonk model is mapped
    to the nearest supported rung, rounding up, so the lane never 400s on it.

    Args:
        body: The serialized chat completion request.

    Returns:
        The body with ``reasoning_effort`` snapped, or unchanged.
    """
    if not _model_matches(body.get("model"), NONCONTIGUOUS_EFFORT_MODELS):
        return body
    effort = body.get("reasoning_effort")
    if not isinstance(effort, str):
        return body
    snapped = _SNAP_UP.get(effort.lower())
    if snapped is None or snapped == effort:
        return body
    return {**body, "reasoning_effort": snapped}


def _rename_reasoning_field(body: dict[str, Any]) -> dict[str, Any]:
    """Rename ``reasoning`` → ``reasoning_content`` on messages and deltas.

    Args:
        body: A chat completion response body or one streaming chunk.

    Returns:
        The same body, with the field renamed where present.
    """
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


post_ir_transforms = (
    NamedTransform(_clamp_body_effort, "clamp_nemochonk_effort()"),
    replace_message_field("role", "developer", "system"),
    default_message_field("content", ""),
    default_tool_description(),
)
pre_ir_transforms = (NamedTransform(_rename_reasoning_field, "rename_reasoning()"),)
ir_transforms = (
    hoist_late_system_messages(),
    NamedIRTransform(_snap_nemochonk_effort, "snap_nemochonk_effort()"),
)

model_list_transform = make_federated_model_list_transform()

response_body_transforms = (rewrite_harmony_tool_calls(),)
