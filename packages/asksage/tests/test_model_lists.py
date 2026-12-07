"""Model discovery for the AskSage Google and embeddings lanes."""

from __future__ import annotations

import pytest

from llm_rosetta.api import get_model_list_transform, get_shim
from llm_rosetta_ext.asksage.model_utils import EMBEDDING_MODEL_IDS

CATALOG_PATH = "https://api.asksage.anl.gov/server/get-models?format=full"


@pytest.fixture(autouse=True)
def _registered(register):
    register("asksage")


@pytest.mark.parametrize(
    "name",
    ("asksage--google_generate", "asksage--embeddings"),
)
def test_catalog_lanes_read_the_native_catalogue(name):
    shim = get_shim(name)
    assert shim is not None
    assert shim.connection.models_path == CATALOG_PATH
    assert get_model_list_transform(name) is not None


def test_google_keeps_only_the_gemini_generate_models():
    transform = get_model_list_transform("asksage--google_generate")
    assert transform is not None

    entries = [
        {"id": "google-gemini-3.7-flash", "vendor": "Google"},
        {"id": "google-gemini-4-argon", "vendor": "Google"},
        {"id": "google-claude-opus-5", "vendor": "Google"},
        {"id": "google-veo-3.1-generate", "vendor": "Google"},
        {"id": "gemini-2.5-flash", "vendor": "Google"},
        {"id": "google-gemini-impostor", "vendor": "Other"},
        {"id": "google-gemini-legacy"},
        {"vendor": "Google"},
    ]

    ids, upstream = transform(entries)

    assert ids == [
        "google-gemini-3.7-flash",
        "google-gemini-4-argon",
        "google-gemini-legacy",
    ]
    assert upstream == {}


def test_embeddings_start_with_the_documented_models():
    transform = get_model_list_transform("asksage--embeddings")
    assert transform is not None

    ids, upstream = transform([])

    assert ids == list(EMBEDDING_MODEL_IDS)
    assert upstream == {}


def test_embeddings_append_catalogue_models_without_duplicates():
    transform = get_model_list_transform("asksage--embeddings")
    assert transform is not None

    entries = [
        {"id": "text-embedding-3-small", "vendor": "OpenAI"},
        {"id": "gemini-embedding-001", "vendor": "Google"},
        {"id": "gpt-5.6-sol", "vendor": "OpenAI"},
        {"vendor": "OpenAI"},
    ]

    ids, upstream = transform(entries)

    assert ids == [*EMBEDDING_MODEL_IDS, "gemini-embedding-001"]
    assert upstream == {}
