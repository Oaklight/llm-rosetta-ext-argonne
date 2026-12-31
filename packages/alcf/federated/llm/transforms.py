"""ALCF federated lane (``inference-api.alcf.anl.gov/api/federated/v1``).

One OpenAI-shaped endpoint in front of every ALCF cluster.  The vLLM fleet
behind it renames the reasoning channel to ``reasoning`` (same as the
per-cluster lanes), so the converter's ``reasoning_content`` is restored
here.

NemoChonk rejects every effort outside ``low``/``high``/``max`` with a 400,
and the core clamp is a contiguous ``[low, max]`` window, so the shared
helpers snap the leftover rungs (``minimal``/``medium``/``xhigh``) up before
the request is serialized and re-clamp the serialized body as a backstop.
"""

from __future__ import annotations

from ...model_utils import (
    clamp_nemochonk_effort,
    make_federated_model_list_transform,
    rename_reasoning_field,
    snap_nemochonk_effort,
)
from llm_rosetta.contracts.transform import (
    NamedIRTransform,
    NamedTransform,
    default_tool_description,
    default_message_field,
    hoist_late_system_messages,
    replace_message_field,
    rewrite_harmony_tool_calls,
)

post_ir_transforms = (
    NamedTransform(clamp_nemochonk_effort, "clamp_nemochonk_effort()"),
    replace_message_field("role", "developer", "system"),
    default_message_field("content", ""),
    default_tool_description(),
)
pre_ir_transforms = (NamedTransform(rename_reasoning_field, "rename_reasoning()"),)
ir_transforms = (
    hoist_late_system_messages(),
    NamedIRTransform(snap_nemochonk_effort, "snap_nemochonk_effort()"),
)

model_list_transform = make_federated_model_list_transform()

response_body_transforms = (rewrite_harmony_tool_calls(),)
