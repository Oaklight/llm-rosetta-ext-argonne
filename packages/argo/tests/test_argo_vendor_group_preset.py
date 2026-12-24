"""The vendor group preset declares Argo's channels and default.

The preset is read from the vendor manifest without core's loader, so this
test runs against any core that can parse YAML.  The channel choice itself
comes from the lanes' model-list transforms, asserted here too: Claude is
messages-only because the chat lane excludes Anthropic.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from llm_rosetta.contracts.yaml import load as load_yaml

_FOLDER = Path(__file__).resolve().parents[1]
_SAMPLE = [
    {"id": "Claude Opus 5", "internal_id": "claudeopus5", "owned_by": "anthropic"},
    {"id": "GPT-5", "internal_id": "gpt5", "owned_by": "openai"},
    {"id": "text-embedding-3-small", "internal_id": "v3small", "owned_by": "openai"},
]


@pytest.fixture()
def preset():
    group = load_yaml((_FOLDER / "provider_group.yaml").read_text(encoding="utf-8"))
    assert isinstance(group, dict)
    return group


def test_channels_and_default(preset):
    assert preset["label"] == "Argo (Argonne)"
    assert preset["default_channel"] == "chat"
    assert preset["channels"] == {
        "chat": "argo--chat_completions",
        "messages": "argo--messages",
        "responses": "argo--open_responses",
    }
    assert preset["typed_faces"] == {"embeddings": "argo--embeddings"}


def test_every_named_shim_is_declared_by_the_plugin(preset):
    plugin = load_yaml((_FOLDER / "plugin.yaml").read_text(encoding="utf-8"))
    provided = set(plugin["provides"]["shims"])
    named = set(preset["channels"].values()) | set(preset["typed_faces"].values())
    assert named <= provided


def test_claude_is_messages_only():
    import llm_rosetta_ext.argo.model_utils as model_utils

    chat, _ = model_utils.chat_model_list_transform(_SAMPLE)
    messages, _ = model_utils.messages_model_list_transform(_SAMPLE)
    responses, _ = model_utils.open_responses_model_list_transform(_SAMPLE)
    assert "argo:claude-opus-5" not in chat
    assert messages == ["argo:claude-opus-5"]
    assert "argo:claude-opus-5" not in responses


def test_no_implicit_route_table(preset):
    """Argo routes by the lanes' own lists, never by a copied id table."""
    assert preset.get("model_routes") in (None, {})


def test_core_loader_accepts_the_shipped_preset():
    """Run the real parser when this core has the preset contract (0.15+)."""
    import llm_rosetta.api as api

    describe = getattr(api, "describe_vendor_manifest", None)
    if describe is None:
        pytest.skip("this core predates the preset contract")
    described = describe(_FOLDER)
    if getattr(described, "provider_group", None) is None:
        pytest.skip("this core predates the preset contract")
    assert described.provider_group.vendor == "argo"
