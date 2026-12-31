"""Shared model-list utilities for ALCF provider shims.

ALCF's ``/resource_server/{cluster}/models`` endpoint returns a bare
JSON array of model objects (not wrapped in ``{data: [...]}``) and may
include models from multiple frameworks.  Each cluster shim filters
by its target framework.  The federated lane filters by advertised API
protocol instead: see :func:`make_federated_model_list_transform`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

ModelListTransform = Callable[[list[dict[str, Any]]], tuple[list[str], dict[str, str]]]


def make_alcf_model_list_transform(
    framework: str,
) -> ModelListTransform:
    """Return a model_list_transform that filters by *framework*.

    Args:
        framework: Only include models whose ``framework`` field matches
            this value (e.g. ``"vllm"``, ``"api"``).
    """

    def model_list_transform(
        raw_entries: list[dict[str, Any]],
    ) -> tuple[list[str], dict[str, str]]:
        ids: list[str] = []
        for m in raw_entries:
            fw = m.get("framework", "")
            if fw != framework:
                continue
            model_id = m.get("id", "")
            if model_id:
                ids.append(model_id)
        # No upstream ID remapping — ALCF model IDs are used as-is
        return ids, {}

    return model_list_transform


def make_federated_model_list_transform() -> ModelListTransform:
    """Return the model-list transform for the federated lane.

    The federated ``/models`` payload is an OpenAI-style envelope whose
    ``data`` mixes chat models with embeddings, triton-rpc services and
    segmentation models.  The chat lane can only serve entries whose
    ``api_protocols`` advertise ``chat_completions`` (or ``messages`` /
    ``responses``); the rest are dropped.  Entries with no capability
    metadata are kept (the endpoint always sends it today; if it ever stops,
    hiding every model would be worse than listing a few that refuse).
    Order is preserved so the catalogue reads the way the endpoint publishes
    it.
    """

    chat_protocols = {"chat_completions", "messages", "responses"}

    def model_list_transform(
        raw_entries: list[dict[str, Any]],
    ) -> tuple[list[str], dict[str, str]]:
        ids: list[str] = []
        for entry in raw_entries:
            capabilities = entry.get("capabilities") or {}
            protocols = capabilities.get("api_protocols")
            if isinstance(protocols, list):
                if not any(p in chat_protocols for p in protocols):
                    continue
            model_id = entry.get("id", "")
            if model_id:
                ids.append(model_id)
        # No upstream ID remapping - the federated lane routes by model id.
        return ids, {}

    return model_list_transform
