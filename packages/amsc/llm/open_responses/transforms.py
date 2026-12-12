"""AmSC MAG Responses hooks."""

from __future__ import annotations

from llm_rosetta.contracts.transform import NamedTransform

from ...model_utils import apply_responses_modifiers, chat_model_list_transform

model_list_transform = chat_model_list_transform
post_ir_transforms = (
    NamedTransform(apply_responses_modifiers, "amsc_responses_modifiers()"),
)
