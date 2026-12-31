"""Parity of the packaged shims with the built-ins they replace."""

from __future__ import annotations

import pytest

from llm_rosetta.api import get_shim
from llm_rosetta.contracts.transform import apply_transforms

SHIMS = (
    "alcf_metis--chat_completions",
    "alcf_minerva--chat_completions",
    "alcf_sophia--chat_completions",
    "alcf_tara--chat_completions",
    "alcf_federated--chat_completions",
)


@pytest.fixture(autouse=True)
def _registered(register):
    register("alcf")


@pytest.mark.parametrize("name", SHIMS)
def test_shim_uses_the_canonical_format_pair(name):
    shim = get_shim(name)
    assert shim is not None
    assert shim.model_type == "llm"
    assert shim.format == "chat_completions"


def test_sophia_clamps_the_effort_ladder():
    """vLLM answers 500 outside low/medium/high, so the range must reach it."""
    shim = get_shim("alcf_sophia--chat_completions")
    assert shim is not None
    assert shim.reasoning is not None
    assert shim.reasoning.effort_field == "reasoning_effort"
    assert shim.reasoning.effort_range == ("low", "high")


def test_tara_clamps_the_effort_ladder():
    """Default is gpt-oss-safe; per-model overrides widen where probed."""
    shim = get_shim("alcf_tara--chat_completions")
    assert shim is not None
    assert shim.reasoning is not None
    assert shim.reasoning.effort_field == "reasoning_effort"
    assert shim.reasoning.effort_range == ("low", "high")
    assert shim.model_reasoning is not None
    assert shim.model_reasoning["inkling-bf16"].effort_range == ("none", "max")
    assert shim.model_reasoning["muse-spark-bf16"].effort_range == ("low", "xhigh")
    assert shim.model_reasoning["openai/gpt-oss-120b"].effort_range == ("low", "high")
    assert shim.model_reasoning["beam-1.0-fp8"].effort_range == ("minimal", "max")
    assert shim.model_reasoning["nemochonk-flash"].effort_range == ("low", "max")
    assert shim.model_reasoning["nemochonk-nano"].effort_range == ("low", "max")


def test_federated_clamps_effort_ladders_per_model():
    """Federated clusters clamp to low/high/high, nemochonk to low/high/max."""
    shim = get_shim("alcf_federated--chat_completions")
    assert shim is not None
    assert shim.reasoning is not None
    assert shim.reasoning.effort_field == "reasoning_effort"
    assert shim.reasoning.effort_range == ("low", "high")
    assert shim.model_reasoning is not None
    assert shim.model_reasoning["nemochonk-flash"].effort_range == ("low", "max")
    assert shim.model_reasoning["nemochonk-nano"].effort_range == ("low", "max")
    assert shim.model_reasoning["muse-spark-bf16"].effort_range == ("low", "xhigh")
    assert shim.model_reasoning["inkling-2-small"].effort_range == ("none", "max")


def test_federated_renames_reasoning_on_message_and_delta():
    """The federated vLLM fleet exposes ``reasoning``; the converter reads ``reasoning_content``."""
    shim = get_shim("alcf_federated--chat_completions")
    assert shim is not None
    body = {
        "choices": [
            {
                "message": {"reasoning": "non-streaming"},
                "delta": {"reasoning": "streaming"},
            }
        ]
    }
    out = apply_transforms(shim.pre_ir_transforms, body)
    choice = out["choices"][0]
    assert choice["message"]["reasoning_content"] == "non-streaming"
    assert choice["delta"]["reasoning_content"] == "streaming"
    assert "reasoning" not in choice["message"]
    assert "reasoning" not in choice["delta"]


def test_nemochonk_effort_snaps_upward_on_every_lane():
    """``medium``/``xhigh`` are rejected upstream, so the shims snap them up."""
    from llm_rosetta_ext.alcf import model_utils

    for lane in ("alcf_minerva--chat_completions", "alcf_tara--chat_completions", "alcf_federated--chat_completions"):
        shim = get_shim(lane)
        assert shim is not None
        body_fn = next(t for t in shim.post_ir_transforms if getattr(t, "_repr", "") == "clamp_nemochonk_effort()")
        ir_fn = next(t for t in shim.ir_transforms if getattr(t, "_repr", "") == "snap_nemochonk_effort()")
        body = {"model": "nemochonk-flash", "reasoning_effort": "medium"}
        assert body_fn(dict(body))["reasoning_effort"] == "high"
        ir = {"model": "nemochonk-flash", "reasoning": {"effort": "xhigh"}}
        assert ir_fn(dict(ir), None)["reasoning"]["effort"] == "max"
        untouched = {"model": "muse-spark-bf16", "reasoning_effort": "medium"}
        assert body_fn(dict(untouched)) == untouched


def test_tara_renames_reasoning_on_message_and_delta():
    """Tara vLLM exposes ``reasoning``; the converter reads ``reasoning_content``."""
    shim = get_shim("alcf_tara--chat_completions")
    assert shim is not None
    body = {
        "choices": [
            {
                "message": {"reasoning": "non-streaming"},
                "delta": {"reasoning": "streaming"},
            }
        ]
    }
    out = apply_transforms(shim.pre_ir_transforms, body)
    choice = out["choices"][0]
    assert choice["message"]["reasoning_content"] == "non-streaming"
    assert choice["delta"]["reasoning_content"] == "streaming"
    assert "reasoning" not in choice["message"]
    assert "reasoning" not in choice["delta"]


def test_sophia_renames_reasoning_on_message_and_delta():
    """vLLM exposes ``reasoning``; the converter reads ``reasoning_content``."""
    shim = get_shim("alcf_sophia--chat_completions")
    assert shim is not None
    body = {
        "choices": [
            {
                "message": {"reasoning": "non-streaming"},
                "delta": {"reasoning": "streaming"},
            }
        ]
    }
    out = apply_transforms(shim.pre_ir_transforms, body)
    choice = out["choices"][0]
    assert choice["message"]["reasoning_content"] == "non-streaming"
    assert choice["delta"]["reasoning_content"] == "streaming"
    assert "reasoning" not in choice["message"]
    assert "reasoning" not in choice["delta"]


@pytest.mark.parametrize("name", SHIMS)
def test_model_list_transform_is_exported(name):
    from llm_rosetta_ext.alcf import model_utils

    assert callable(model_utils.make_alcf_model_list_transform)


def test_the_four_clusters_share_a_group():
    for name in SHIMS:
        shim = get_shim(name)
        assert shim is not None
        assert shim.group == "alcf"


@pytest.mark.parametrize("name", SHIMS)
def test_the_credential_comes_from_the_vendor_manifest(name):
    """One exchange, declared once, inherited by every cluster.

    The vendor ships ``auth.py`` beside its manifest, so the credential is
    minted in code for all four lanes.  A shim declares one form of its
    credential exchange, so neither an argv nor a static key may sit beside it.
    """
    shim = get_shim(name)
    assert shim is not None
    assert shim.manifest is not None
    assert shim.manifest.path.name == "provider.yaml"
    assert shim.connection.token_command is None
    assert shim.connection.api_key_env is None
    assert shim.auth is not None
    assert shim.auth is shim.manifest.auth
    assert shim.auth.kind == "oauth"
    assert shim.auth.consumes_key is False


def test_minerva_shim_renames_reasoning_like_the_other_vllm_lanes():
    """Minerva exposes ``reasoning`` on nemochonk, so the converter must see ``reasoning_content``."""
    shim = get_shim("alcf_minerva--chat_completions")
    assert shim is not None
    body = {"choices": [{"message": {"reasoning": "non-streaming"}, "delta": {"reasoning": "streaming"}}]}
    out = apply_transforms(shim.pre_ir_transforms, body)
    assert out["choices"][0]["message"]["reasoning_content"] == "non-streaming"
    assert out["choices"][0]["delta"]["reasoning_content"] == "streaming"


def test_federated_model_list_keeps_only_chat_capable_models():
    """The federated catalogue mixes chat, embeddings and segmentation models."""
    from llm_rosetta_ext.alcf.model_utils import make_federated_model_list_transform

    transform = make_federated_model_list_transform()
    raw = [
        {"id": "nemochonk-nano", "capabilities": {"api_protocols": ["chat_completions", "responses", "messages"]}},
        {"id": "Salesforce/SFR-Embedding-Mistral", "capabilities": {"api_protocols": ["embeddings"]}},
        {"id": "amsc-d3/nugraph2", "capabilities": {"api_protocols": ["triton-rpc"]}},
        {"id": "sam3", "capabilities": {"api_protocols": ["promptable-segmentation"]}},
        {"id": "inkling-2-small", "capabilities": {"api_protocols": ["messages"]}},
        {"id": "no-protocols", "capabilities": {}},
        {"id": "", "capabilities": {"api_protocols": ["chat_completions"]}},
    ]
    ids, upstream = transform(raw)
    assert ids == ["nemochonk-nano", "inkling-2-small", "no-protocols"]
    assert upstream == {}
