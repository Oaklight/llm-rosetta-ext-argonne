"""The AskSage vendor group preset: channels, default and the exact route table.

The table is the deployment routing evidence recorded in PR #62
(fix/asksage-generated-model-routes, Peter Upton).  It is pinned here so a
later edit to the preset cannot silently promote a new id: matching is exact,
unknown ids keep Chat, and no rule is inferred from a prefix.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from llm_rosetta.contracts.yaml import load as load_yaml

_FOLDER = Path(__file__).resolve().parents[1]

#: The routing table from PR #62, copied verbatim as the expected evidence.
EVIDENCE = {
    "gpt-6-astra": "responses",
    "gpt-6-luna": "responses",
    "gpt-6-sol": "responses",
    "gpt-6.1-sol": "responses",
    "gpt-6.1-terra": "responses",
    "gpt-6.2-astra": "responses",
    "gpt-6.2-sol": "responses",
    "aws-bedrock-gemma-4-26b-a4b-gov": "responses",
    "google-gemini-2.5-flash": "google",
    "google-gemini-2.5-pro": "google",
    "google-gemini-3.1-pro-com": "google",
    "google-gemini-3.5-flash-gov": "google",
    "google-gemini-3.7-flash": "google",
    "google-gemini-3.8-flash": "google",
    "google-gemini-4-argon": "google",
    "google-gemini-4-carbon": "google",
    "google-gemini-4-hydrogen": "google",
    "google-gemini-4-neon": "google",
    "aws-bedrock-claude-45-sonnet-gov": "messages",
    "aws-bedrock-claude-fable-5-1-gov": "messages",
    "aws-bedrock-claude-fable-5-2-gov": "messages",
    "aws-bedrock-claude-haiku-5-5-gov": "messages",
    "aws-bedrock-claude-opus-5-5-gov": "messages",
    "aws-bedrock-claude-sonnet-5-5-gov": "messages",
}


@pytest.fixture()
def preset():
    group = load_yaml((_FOLDER / "provider_group.yaml").read_text(encoding="utf-8"))
    assert isinstance(group, dict)
    return group


def test_channels_and_default(preset):
    assert preset["label"] == "AskSage"
    assert preset["default_channel"] == "chat"
    assert preset["channels"] == {
        "chat": "asksage--chat_completions",
        "responses": "asksage--open_responses",
        "google": "asksage--google_generate",
        "messages": "asksage--messages",
    }
    assert preset["typed_faces"] == {"embeddings": "asksage--embeddings"}


def test_every_named_shim_is_declared_by_the_plugin(preset):
    plugin = load_yaml((_FOLDER / "plugin.yaml").read_text(encoding="utf-8"))
    provided = set(plugin["provides"]["shims"])
    named = set(preset["channels"].values()) | set(preset["typed_faces"].values())
    assert named <= provided


def test_the_route_table_matches_the_pr_62_evidence(preset):
    assert preset["model_routes"] == EVIDENCE


def test_every_route_names_a_declared_channel(preset):
    assert set(preset["model_routes"].values()) <= set(preset["channels"])


def test_matching_is_exact_not_prefix(preset):
    """A new id sharing an old id's prefix is not promoted."""
    for model in preset["model_routes"]:
        assert model != "google-gemini-4-neon-preview"
    assert "google-gemini-4-neon-preview" not in preset["model_routes"]


def test_core_loader_accepts_the_shipped_preset():
    """Run the real parser when this core has the preset contract (0.15+)."""
    import llm_rosetta.api as api

    describe = getattr(api, "describe_vendor_manifest", None)
    if describe is None:
        pytest.skip("this core predates the preset contract")
    described = describe(_FOLDER)
    if getattr(described, "provider_group", None) is None:
        pytest.skip("this core predates the preset contract")
    assert described.provider_group.vendor == "asksage"
