"""The folder registers five AmSC MAG shims through the public shim API."""

from __future__ import annotations

import pytest

from llm_rosetta.api import get_shim

SHIMS = {
    "amsc--chat_completions": ("llm", "chat_completions"),
    "amsc--open_responses": ("llm", "open_responses"),
    "amsc--messages": ("llm", "messages"),
    "amsc--google_generate": ("llm", "google_generate"),
    "amsc--embeddings": ("embeddings", "openai"),
}

HOST = "https://mag.genesis.americansciencecloud.org"


@pytest.fixture()
def _registered(register):
    register("amsc")


@pytest.mark.parametrize(("name", "pair"), sorted(SHIMS.items()))
def test_registers_the_shim(_registered, name, pair):
    shim = get_shim(name)
    assert shim is not None
    assert (shim.model_type, shim.format) == pair
    assert shim.connection.api_key_env == "AMSC_TOKEN"


def test_the_vendor_is_one_group(_registered):
    for name in SHIMS:
        shim = get_shim(name)
        assert shim is not None
        assert shim.group == "amsc"
        assert shim.group_label == "AmSC MAG"


def test_each_lane_names_the_mag_host(_registered):
    assert get_shim("amsc--chat_completions").connection.base_url == f"{HOST}/v1"
    assert get_shim("amsc--open_responses").connection.base_url == f"{HOST}/v1"
    assert get_shim("amsc--messages").connection.base_url == HOST
    assert get_shim("amsc--google_generate").connection.base_url == HOST
    assert get_shim("amsc--embeddings").connection.base_url == f"{HOST}/v1"


def test_the_embeddings_lane_is_the_bare_tail(_registered):
    shim = get_shim("amsc--embeddings")
    assert shim.connection.default_path == "/embeddings"
    assert shim.connection.models_path == "/models"


def test_responses_declares_the_resp_prefix(_registered):
    assert get_shim("amsc--open_responses").response_id_prefix == "resp_"


def test_a_missing_allocation_is_a_request_refusal(_registered):
    for name in SHIMS:
        shim = get_shim(name)
        assert shim is not None
        assert [
            (rule.pattern, rule.error_class) for rule in shim.error_class_rules
        ] == [("amsc_provider_alloc_required", "request")]


def test_the_messages_lane_overrides_the_auth_header(_registered):
    """MAG's /v1/messages rejects x-api-key; the vendor exchange supplies Bearer."""
    shim = get_shim("amsc--messages")
    assert shim is not None
    assert shim.connection.auth_header == "Authorization"
    assert shim.connection.token_command is None


def test_every_lane_shares_the_vendor_exchange(_registered):
    """One exchange reads the provider form and serves every lane."""
    exchanges = set()
    for name in SHIMS:
        shim = get_shim(name)
        assert shim is not None
        assert shim.auth is not None
        assert shim.auth is shim.manifest.auth
        assert shim.auth.kind == "pat"
        assert shim.auth.consumes_key is True
        exchanges.add(id(shim.auth))
    assert len(exchanges) == 1


def test_the_vendor_declares_the_allocated_providers_field(_registered):
    """The auth page renders this input; the exchange publishes its value."""
    shim = get_shim("amsc--chat_completions")
    assert shim is not None
    assert [field["key"] for field in shim.fields] == ["providers"]


@pytest.mark.parametrize(
    "name",
    ["amsc--chat_completions", "amsc--open_responses", "amsc--messages"],
)
def test_the_effort_ladder_reaches_mag_max(_registered, name):
    shim = get_shim(name)
    assert shim is not None
    assert shim.reasoning is not None
    assert shim.reasoning.effort_range == ("minimal", "max")
