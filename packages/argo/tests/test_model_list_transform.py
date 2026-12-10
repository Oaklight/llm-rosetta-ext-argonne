"""Tests for the shared Argo model_list_transform hook."""

from __future__ import annotations


from llm_rosetta_ext.argo.model_utils import (
    chat_model_list_transform,
    embeddings_model_list_transform,
    messages_model_list_transform,
    model_list_transform,
    open_responses_model_list_transform,
)


class TestModelListTransform:
    """Unit tests for model_list_transform slug generation and upstream mapping."""

    def test_normal_input(self):
        """Human-readable id is slugified with argo: prefix; internal_id is mapped."""
        raw = [{"id": "Claude Opus 5", "internal_id": "claudeopus5"}]
        ids, upstream = model_list_transform(raw)
        assert ids == ["argo:claude-opus-5"]
        assert upstream == {"argo:claude-opus-5": "claudeopus5"}

    def test_multiple_models(self):
        """Multiple entries are all processed with argo: prefix."""
        raw = [
            {"id": "Claude Opus 5", "internal_id": "claudeopus5"},
            {"id": "GPT 4o Mini", "internal_id": "gpt4omini"},
        ]
        ids, upstream = model_list_transform(raw)
        assert ids == ["argo:claude-opus-5", "argo:gpt-4o-mini"]
        assert upstream == {
            "argo:claude-opus-5": "claudeopus5",
            "argo:gpt-4o-mini": "gpt4omini",
        }

    def test_empty_id_skipped(self):
        """Entries with empty id are excluded from the result."""
        raw = [
            {"id": "", "internal_id": "ghost"},
            {"id": "Claude Opus 5", "internal_id": "claudeopus5"},
        ]
        ids, upstream = model_list_transform(raw)
        assert ids == ["argo:claude-opus-5"]
        assert upstream == {"argo:claude-opus-5": "claudeopus5"}

    def test_no_internal_id_passthrough(self):
        """When internal_id is absent, the raw id is passed through as-is."""
        raw = [{"id": "argo:claude-opus-5"}]
        ids, upstream = model_list_transform(raw)
        assert ids == ["argo:claude-opus-5"]
        assert upstream == {}

    def test_no_internal_id_plain_name(self):
        """A plain model name without internal_id passes through unchanged."""
        raw = [{"id": "gpt-4o"}]
        ids, upstream = model_list_transform(raw)
        assert ids == ["gpt-4o"]
        assert upstream == {}

    def test_display_always_has_prefix(self):
        """Even when slug matches internal_id, argo: prefix causes a mapping."""
        raw = [{"id": "gpt-4o", "internal_id": "gpt-4o"}]
        ids, upstream = model_list_transform(raw)
        assert ids == ["argo:gpt-4o"]
        assert upstream == {"argo:gpt-4o": "gpt-4o"}

    def test_double_spaces(self):
        """Double spaces produce a single hyphen, not double hyphens."""
        raw = [{"id": "Claude  Opus  5", "internal_id": "claudeopus5"}]
        ids, upstream = model_list_transform(raw)
        assert ids == ["argo:claude-opus-5"]

    def test_special_characters(self):
        """Parentheses, slashes, and other special chars are collapsed; dots preserved."""
        raw = [{"id": "Model (v2.1/beta)", "internal_id": "modelv21beta"}]
        ids, upstream = model_list_transform(raw)
        assert ids == ["argo:model-v2.1-beta"]
        assert upstream == {"argo:model-v2.1-beta": "modelv21beta"}

    def test_leading_trailing_whitespace(self):
        """Leading/trailing whitespace does not produce leading/trailing hyphens."""
        raw = [{"id": "  Claude Opus 5  ", "internal_id": "claudeopus5"}]
        ids, upstream = model_list_transform(raw)
        assert ids == ["argo:claude-opus-5"]

    def test_empty_list(self):
        """Empty input returns empty results."""
        ids, upstream = model_list_transform([])
        assert ids == []
        assert upstream == {}

    def test_missing_id_key(self):
        """Entry without id key at all is skipped."""
        raw = [{"internal_id": "orphan"}]
        ids, upstream = model_list_transform(raw)
        assert ids == []
        assert upstream == {}

    def test_mixed_with_and_without_internal_id(self):
        """Entries with internal_id get transformed; without get passed through."""
        raw = [
            {"id": "Claude Opus 5", "internal_id": "claudeopus5"},
            {"id": "argo:claude-opus-4.7"},
        ]
        ids, upstream = model_list_transform(raw)
        assert ids == ["argo:claude-opus-5", "argo:claude-opus-4.7"]
        assert upstream == {"argo:claude-opus-5": "claudeopus5"}


class TestEmbeddingsModelListTransform:
    """The embeddings picker keeps only models its endpoint can serve."""

    def test_filters_chat_models_and_maps_internal_ids(self):
        raw = [
            {"id": "GPT 5", "internal_id": "gpt5"},
            {"id": "Text Embedding 3 Small", "internal_id": "v3small"},
            {"id": "text-embedding-3-large", "internal_id": "v3large"},
            {"id": "Claude Opus 5", "internal_id": "claudeopus5"},
        ]

        ids, upstream = embeddings_model_list_transform(raw)

        assert ids == [
            "argo:text-embedding-3-small",
            "argo:text-embedding-3-large",
        ]
        assert upstream == {
            "argo:text-embedding-3-small": "v3small",
            "argo:text-embedding-3-large": "v3large",
        }

    def test_keeps_legacy_ada_by_internal_id(self):
        raw = [{"id": "Legacy embedding model", "internal_id": "ada002"}]

        ids, upstream = embeddings_model_list_transform(raw)

        assert ids == ["argo:legacy-embedding-model"]
        assert upstream == {"argo:legacy-embedding-model": "ada002"}

    def test_passthrough_entry_without_internal_id(self):
        raw = [{"id": "text-embedding-ada-002"}]

        ids, upstream = embeddings_model_list_transform(raw)

        assert ids == ["text-embedding-ada-002"]
        assert upstream == {}

    def test_returns_empty_when_no_embedding_models_are_listed(self):
        ids, upstream = embeddings_model_list_transform(
            [{"id": "GPT 5", "internal_id": "gpt5"}]
        )

        assert ids == []
        assert upstream == {}


CATALOGUE = [
    {"id": "GPT-4o", "internal_id": "gpt4o", "owned_by": "openai"},
    {"id": "Claude Opus 5", "internal_id": "claudeopus5", "owned_by": "anthropic"},
    {"id": "Gemini 2.5 Pro", "internal_id": "gemini25pro", "owned_by": "google"},
    {"id": "Text Embedding 3 Small", "internal_id": "v3small", "owned_by": "openai"},
    {"id": "Pass-through", "internal_id": "passthrough"},
]


def test_chat_lane_keeps_openai_and_google_only():
    ids, _ = chat_model_list_transform(CATALOGUE)
    assert ids == ["argo:gpt-4o", "argo:gemini-2.5-pro", "argo:pass-through"]


def test_messages_lane_keeps_claude_only():
    ids, _ = messages_model_list_transform(CATALOGUE)
    assert ids == ["argo:claude-opus-5"]


def test_responses_lane_keeps_openai_only():
    ids, _ = open_responses_model_list_transform(CATALOGUE)
    assert ids == ["argo:gpt-4o"]
