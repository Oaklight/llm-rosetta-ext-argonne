"""ALCF Minerva (NVIDIA B200) schema transforms.

Minerva hosts nemotron-3-ultra and inkling-bf16.  Strip unsupported
fields and downgrade the ``developer`` role.

Note: inkling-bf16 has an intermittent (~35%) tool-call bug where it
emits ``<|content_invoke_tool_json|>`` as plain text instead of a
structured ``tool_calls`` field.  This is a response-side issue that
cannot be addressed by request transforms; see the ATPI toolfix proxy
or the planned gateway response-transform pipeline for a fix.

NemoChonk (``nemochonk-flash``, ``nemochonk-nano``) accepts only
``low``, ``high`` and ``max`` for ``reasoning_effort``; the shim snaps the
rest of the ladder upward and clamps the wire value as well.
"""

from ...model_utils import (
    clamp_nemochonk_effort,
    make_alcf_model_list_transform,
    rename_reasoning_field,
    snap_nemochonk_effort,
)
from llm_rosetta.contracts.transform import (
    NamedIRTransform,
    NamedTransform,
    rewrite_harmony_tool_calls,
    default_tool_description,
    default_message_field,
    hoist_late_system_messages,
    replace_message_field,
    strip_fields,
)

post_ir_transforms = (
    NamedTransform(clamp_nemochonk_effort, "clamp_nemochonk_effort()"),
    strip_fields("logprobs", "top_logprobs"),
    replace_message_field("role", "developer", "system"),
    default_message_field("content", ""),
    default_tool_description(),
)
# Minerva, like the other vLLM lanes, emits the reasoning channel as
# ``reasoning``; the converter reads ``reasoning_content``.
pre_ir_transforms = (NamedTransform(rename_reasoning_field, "rename_reasoning()"),)
ir_transforms = (
    hoist_late_system_messages(),
    NamedIRTransform(snap_nemochonk_effort, "snap_nemochonk_effort()"),
)

model_list_transform = make_alcf_model_list_transform("api")

response_body_transforms = (rewrite_harmony_tool_calls(),)
