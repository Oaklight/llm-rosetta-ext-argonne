"""The model-list filters and the model-string rewrites MAG requires."""

from __future__ import annotations

import asyncio

import pytest

from llm_rosetta.api import get_shim
from llm_rosetta.contracts.auth import AuthContext, AuthExchangeError
from llm_rosetta.contracts.transform import apply_transforms
from llm_rosetta_ext.amsc.model_utils import (
    apply_chat_modifiers,
    apply_messages_modifiers,
    apply_responses_modifiers,
    chat_model_list_transform,
    embeddings_model_list_transform,
    filter_entries,
    providers_from_env,
)

CATALOGUE = [
    {"id": "gpt-6-luna", "mode": "chat"},
    {"id": "gpt-6-luna@openai", "mode": "chat"},
    {"id": "gpt-6-luna-high@openai", "mode": "chat"},
    {"id": "gpt-6-luna-high-flex@openai", "mode": "chat"},
    {"id": "gemma-4-thinking@cborg"},
    {"id": "gemma-4-thinking-compact@cborg"},
    {"id": "mag-bench-fast"},
    {"id": "claude-haiku-5-5@amazon", "mode": "chat"},
    {"id": "gemini-flash@google", "mode": "chat"},
    {"id": "gemini-flash", "mode": "chat"},
    {"id": "text-embedding-3-large@openai", "mode": "embedding"},
    {"id": "text-embedding-3-large", "mode": "embedding"},
    {"id": "nomic-embed-text@cborg", "mode": "embedding"},
]


def test_chat_list_keeps_canonical_rows_only():
    ids, upstream = chat_model_list_transform(CATALOGUE)
    assert ids == [
        "gpt-6-luna",
        "gpt-6-luna@openai",
        "gemma-4-thinking@cborg",
        "claude-haiku-5-5@amazon",
        "gemini-flash@google",
        "gemini-flash",
    ]
    assert upstream == {}


def test_embeddings_list_keeps_only_the_embedding_mode():
    ids, upstream = embeddings_model_list_transform(CATALOGUE)
    assert ids == [
        "text-embedding-3-large@openai",
        "text-embedding-3-large",
        "nomic-embed-text@cborg",
    ]
    assert upstream == {}


def test_providers_from_env_accepts_at_names_and_star(monkeypatch):
    monkeypatch.setenv("AMSC_PROVIDERS", " @OpenAI, cborg ")
    assert providers_from_env() == frozenset({"openai", "cborg"})
    monkeypatch.setenv("AMSC_PROVIDERS", "*")
    assert providers_from_env() is None
    monkeypatch.setenv("AMSC_PROVIDERS", "")
    assert providers_from_env() is None


def test_filter_entries_keeps_free_cborg_and_drops_other_buckets():
    entries = [
        {"id": "gpt-6-luna@openai"},
        {"id": "gpt-6-luna"},
        {"id": "gemini-flash@google"},
        {"id": "gemini-flash"},
        {"id": "gemma-4@cborg"},
    ]
    kept = [entry["id"] for entry in filter_entries(entries, frozenset({"openai"}))]
    assert kept == ["gpt-6-luna@openai", "gpt-6-luna", "gemma-4@cborg"]


def test_an_openai_filter_narrows_the_chat_list(monkeypatch):
    monkeypatch.setenv("AMSC_PROVIDERS", "openai")
    ids, _ = chat_model_list_transform(CATALOGUE)
    assert ids == [
        "gpt-6-luna",
        "gpt-6-luna@openai",
        "gemma-4-thinking@cborg",
    ]


def test_an_openai_filter_narrows_the_embeddings_list(monkeypatch):
    monkeypatch.setenv("AMSC_PROVIDERS", "openai")
    ids, _ = embeddings_model_list_transform(CATALOGUE)
    assert ids == [
        "text-embedding-3-large@openai",
        "text-embedding-3-large",
        "nomic-embed-text@cborg",
    ]


def test_an_unset_filter_lists_every_canonical_row(monkeypatch):
    monkeypatch.delenv("AMSC_PROVIDERS", raising=False)
    ids, _ = chat_model_list_transform(CATALOGUE)
    assert "gemini-flash@google" in ids
    assert "claude-haiku-5-5@amazon" in ids


def test_chat_moves_effort_and_tier_into_the_model():
    body = {
        "model": "gpt-6-luna",
        "reasoning_effort": "high",
        "service_tier": "flex",
        "messages": [],
    }
    out = apply_chat_modifiers(body)
    assert out["model"] == "gpt-6-luna:high:flex"
    assert "reasoning_effort" not in out
    assert "service_tier" not in out


def test_chat_keeps_a_modifier_the_client_wrote():
    out = apply_chat_modifiers(
        {
            "model": "gpt-6-luna:xhigh@openai",
            "reasoning_effort": "low",
            "service_tier": "flex",
        }
    )
    assert out["model"] == "gpt-6-luna:xhigh:flex@openai"


def test_chat_ignores_an_unknown_effort_value():
    out = apply_chat_modifiers({"model": "gpt-6-luna", "reasoning_effort": "default"})
    assert out["model"] == "gpt-6-luna"


def test_a_versioned_claude_without_a_provider_takes_no_effort():
    """MAG returns 400 for ``claude-haiku-5-5:high`` (changelog 2026-12-09)."""
    out = apply_chat_modifiers(
        {"model": "claude-haiku-5-5", "reasoning_effort": "high"}
    )
    assert out["model"] == "claude-haiku-5-5"


def test_a_versioned_claude_with_a_provider_takes_the_effort():
    out = apply_chat_modifiers(
        {"model": "claude-haiku-5-5@amazon", "reasoning_effort": "high"}
    )
    assert out["model"] == "claude-haiku-5-5:high@amazon"


def test_responses_moves_effort_and_keeps_the_other_reasoning_keys():
    body = {
        "model": "gpt-6-luna",
        "reasoning": {"effort": "low", "summary": "auto"},
        "service_tier": "flex",
    }
    out = apply_responses_modifiers(body)
    assert out["model"] == "gpt-6-luna:low:flex"
    assert out["reasoning"] == {"summary": "auto"}


def test_responses_drops_an_empty_reasoning_object():
    out = apply_responses_modifiers(
        {"model": "gpt-6-luna", "reasoning": {"effort": "low"}}
    )
    assert "reasoning" not in out
    assert out["model"] == "gpt-6-luna:low"


def test_messages_moves_output_config_effort():
    body = {
        "model": "gpt-6-luna",
        "output_config": {"effort": "xhigh", "other": True},
    }
    out = apply_messages_modifiers(body)
    assert out["model"] == "gpt-6-luna:xhigh"
    assert out["output_config"] == {"other": True}


def test_messages_drops_an_empty_output_config():
    out = apply_messages_modifiers(
        {"model": "gpt-6-luna", "output_config": {"effort": "low"}}
    )
    assert "output_config" not in out
    assert out["model"] == "gpt-6-luna:low"


@pytest.mark.parametrize(
    ("name", "body", "model"),
    [
        (
            "amsc--chat_completions",
            {"model": "gpt-6-luna", "reasoning_effort": "high"},
            "gpt-6-luna:high",
        ),
        (
            "amsc--open_responses",
            {"model": "gpt-6-luna", "reasoning": {"effort": "high"}},
            "gpt-6-luna:high",
        ),
        (
            "amsc--messages",
            {"model": "gpt-6-luna", "output_config": {"effort": "high"}},
            "gpt-6-luna:high",
        ),
    ],
)
def test_the_loader_wires_the_transform(register, name, body, model):
    register("amsc")
    shim = get_shim(name)
    assert shim is not None
    assert shim.post_ir_transforms
    assert apply_transforms(shim.post_ir_transforms, body)["model"] == model


def test_the_vendor_exchange_prefixes_bearer_only_for_messages(register):
    register("amsc")
    shim = get_shim("amsc--messages")
    assert shim is not None and shim.auth is not None

    def ctx(key: str, shim_name: str) -> AuthContext:
        return AuthContext(
            provider="amsc",
            config={"shim": shim_name},
            input_key=key,
        )

    assert (
        asyncio.run(shim.auth.credential(ctx("abc", "amsc--messages"))) == "Bearer abc"
    )
    assert (
        asyncio.run(shim.auth.credential(ctx("Bearer abc", "amsc--messages")))
        == "Bearer abc"
    )
    assert (
        asyncio.run(shim.auth.credential(ctx("abc", "amsc--chat_completions"))) == "abc"
    )
    assert shim.auth.needs_interactive_setup(ctx("", "amsc--messages")) is False
    assert shim.auth.describe(ctx("", "amsc--messages")) is None
    with pytest.raises(AuthExchangeError):
        asyncio.run(shim.auth.credential(ctx("", "amsc--messages")))


def test_the_exchange_publishes_the_form_value_to_model_utils(register, monkeypatch):
    """The auth-page field reaches the model-list hook through the environment."""
    monkeypatch.delenv("AMSC_PROVIDERS", raising=False)
    register("amsc")
    shim = get_shim("amsc--chat_completions")
    assert shim is not None and shim.auth is not None
    ctx = AuthContext(
        provider="amsc",
        config={
            "shim": "amsc--chat_completions",
            "auth_fields": {"providers": " @OpenAI, cborg "},
        },
        input_key="abc",
    )
    assert asyncio.run(shim.auth.credential(ctx)) == "abc"
    assert providers_from_env() == frozenset({"openai", "cborg"})


def test_clearing_the_form_value_restores_the_environment(register, monkeypatch):
    monkeypatch.setenv("AMSC_PROVIDERS", "external")
    register("amsc")
    shim = get_shim("amsc--chat_completions")
    assert shim is not None and shim.auth is not None

    def ctx(providers: str) -> AuthContext:
        return AuthContext(
            provider="amsc",
            config={
                "shim": "amsc--chat_completions",
                "auth_fields": {"providers": providers},
            },
            input_key="abc",
        )

    asyncio.run(shim.auth.credential(ctx("openai")))
    assert providers_from_env() == frozenset({"openai"})
    asyncio.run(shim.auth.credential(ctx("")))
    assert providers_from_env() == frozenset({"external"})
