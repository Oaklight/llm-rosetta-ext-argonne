"""ALCF Tara (NVIDIA GB300, ``inference-api.alcf.anl.gov/.../tara``) schema transforms.

Tara is vLLM 0.33 serving a mixed fleet: OpenAI gpt-oss (harmony), IBM/NVIDIA
reasoning models that emit a top-level ``reasoning`` field, and non-reasoning
models. Everything here is the union of what the 2026-12-06 probes showed:

* Tara vLLM renames the reasoning channel to ``reasoning``; the chat
  completions converter reads ``reasoning_content``. Renaming here is what
  makes reasoning visible on both the batch and streaming paths.
* The ``developer`` role is downgraded to ``system`` (vLLM here does not map
  it, same as its siblings) and an empty ``content`` is filled in defensively.
* gpt-oss may emit harmony tool-call tokens as raw text on this lane, so the
  harmony rewrite is applied by default.
* ``parallel_tool_calls`` is accepted by Tara (verified 200 on inkling-bf16),
  so unlike metis it is left alone. ``logprobs``/``top_logprobs`` are accepted
  too and left alone.
"""

from __future__ import annotations

from ...model_utils import make_alcf_model_list_transform
from llm_rosetta.contracts.transform import (
    NamedTransform,
    default_tool_description,
    default_message_field,
    hoist_late_system_messages,
    replace_message_field,
    rewrite_harmony_tool_calls,
)


def _rename_reasoning_field(body: dict) -> dict:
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
    replace_message_field("role", "developer", "system"),
    default_message_field("content", ""),
    default_tool_description(),
)
pre_ir_transforms = (NamedTransform(_rename_reasoning_field, "rename_reasoning()"),)
ir_transforms = (hoist_late_system_messages(),)

model_list_transform = make_alcf_model_list_transform("api")

response_body_transforms = (rewrite_harmony_tool_calls(),)
