"""The ALCF config helpers: one gateway config, merged in place."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from llm_rosetta_ext.alcf import config


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.jsonc"
    path.write_text(text, encoding="utf-8")
    return path


EXISTING = """\
// a gateway config with more than one vendor
{
  "config_version": 6,
  "providers": {
    "alcf-metis": {"shim": "alcf_metis--chat_completions"},
    "openai": {
      "shim": "chat_completions",
      "base_url": "https://api.openai.com/v1",
      "api_key": "sk-test",
    },
  },
  "models": {
    "only-alcf": {"providers": [{"name": "alcf-metis"}]},
    "only-openai": "openai",
    "mixed": {"providers": [{"name": "alcf-metis"}, {"name": "openai"}]},
  },
  "server": {"host": "127.0.0.1", "port": 18765, "data_dir": "data"},
  "extensions": {"sources": ["argonne"], "install": ["argonne:argo"]},
}
"""


def _jsonc(text: str) -> dict:
    """Parse the test's own JSONC fixture (trailing commas and comments)."""
    import re

    body = "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("//")
    )
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", body))


_EXISTING = _jsonc(EXISTING)

_REFERENCES = {
    "model_to_providers": {
        "only-alcf": ["alcf-metis"],
        "only-openai": ["openai"],
        "mixed": ["alcf-metis", "openai"],
    },
    "provider_to_models": {
        "alcf-metis": ["only-alcf", "mixed"],
        "openai": ["only-openai", "mixed"],
    },
    "model_lanes": {
        "only-alcf": [{"provider": "alcf-metis", "upstream_model": None}],
        "only-openai": [{"provider": "openai", "upstream_model": None}],
        "mixed": [
            {"provider": "alcf-metis", "upstream_model": None},
            {"provider": "openai", "upstream_model": None},
        ],
    },
    "routing_rules": {"only-alcf": [], "only-openai": [], "mixed": []},
}

_SHOW = {"document": _EXISTING, "references": _REFERENCES}

INCOMING = {
    "providers": {"alcf-tara": {"shim": "alcf_tara--chat_completions"}},
    "models": {
        "new": {"providers": [{"name": "alcf-tara"}]},
        "only-openai": {"providers": [{"name": "alcf-tara"}]},
    },
    "extensions": {"sources": ["argonne"], "install": ["argonne:alcf"]},
}


def test_the_default_config_comes_from_the_gateway_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    assert config.default_config_path() == tmp_path / "config.jsonc"


def test_default_config_path_asks_the_gateway(monkeypatch, tmp_path: Path) -> None:
    seen: list[str] = []

    def fake_paths():
        seen.append("paths")
        return {"paths": {"root": str(tmp_path), "config": str(tmp_path / "c.jsonc")}}

    monkeypatch.setattr(config, "_gw_paths", fake_paths)
    assert config.default_config_path() == tmp_path / "c.jsonc"
    assert seen == ["paths"]


def test_default_config_path_reports_a_gateway_failure(
    monkeypatch, tmp_path: Path
) -> None:
    def missing():
        raise RuntimeError("gateway not installed")

    monkeypatch.setattr(config, "_gw_paths", missing)
    with pytest.raises(config.ConfigError, match="gateway not installed"):
        config.default_config_path()


def test_the_gateway_is_the_only_reader(monkeypatch, tmp_path: Path) -> None:
    """load_document asks the gateway; it never parses the file itself."""
    seen: dict[str, object] = {}

    def fake_show(path, **_kw):
        seen["path"] = path
        return _SHOW

    monkeypatch.setattr(config, "_gw_show", fake_show)
    document = config.load_document(tmp_path / "config.jsonc")
    assert seen["path"] == tmp_path / "config.jsonc"
    assert set(document["providers"]) == {"alcf-metis", "openai"}
    show = config.load_show(tmp_path / "config.jsonc")
    assert show["references"]["model_to_providers"]["only-alcf"] == ["alcf-metis"]


def test_subset_keeps_only_alcf_providers_and_models() -> None:
    # Build the document directly: the test is about the view, not the file.
    view, foreign, mixed = config.subset(_SHOW)
    assert set(view["providers"]) == {"alcf-metis"}
    assert set(view["models"]) == {"only-alcf"}
    assert foreign == ["openai"]
    assert mixed == 1
    assert view["server"] == {"data_dir": "data"}


def test_subset_uses_gateway_references_for_upstream_lanes_and_routing(
    tmp_path: Path, monkeypatch
) -> None:
    """The gateway references decide ownership, including routing targets."""
    from llm_rosetta_ext.alcf import gateway

    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    path = _write(
        tmp_path,
        """\
{
  "config_version": 6,
  "providers": {
    "alcf-metis": {"shim": "alcf_metis--chat_completions"},
    "alcf-tara": {"shim": "alcf_tara--chat_completions"},
    "openai": {
      "shim": "chat_completions",
      "base_url": "https://api.openai.com/v1",
      "api_key": "sk-test"
    }
  },
  "models": {
    "upstream-lanes": {
      "providers": [
        {"name": "alcf-metis", "upstream_model": "meta/llama"},
        {"name": "alcf-tara", "upstream_model": "tara-model"}
      ]
    },
    "routing-owned": {
      "provider": "alcf-metis",
      "routing": {"rules": [{"pause": "alcf-tara"}]}
    },
    "routing-added": {
      "provider": "openai",
      "routing": {"rules": [{"use": "alcf-metis"}]}
    },
    "routing-paused": {
      "provider": "alcf-metis",
      "routing": {"rules": [{"pause": "openai"}]}
    },
    "foreign": "openai"
  }
}
""",
    )

    show = gateway.config_show(path)
    view, foreign, mixed = config.subset(show)

    assert set(view["models"]) == {"upstream-lanes", "routing-owned"}
    assert view["models"]["upstream-lanes"] == {
        "providers": [
            {"name": "alcf-metis", "upstream_model": "meta/llama"},
            {"name": "alcf-tara", "upstream_model": "tara-model"},
        ]
    }
    assert view["models"]["routing-owned"]["routing"]["rules"] == [
        {"pause": "alcf-tara"}
    ]
    assert foreign == ["openai"]
    assert mixed == 2


def test_merge_preserves_other_vendors_and_the_server() -> None:
    merged, skipped = config.merge_document(_SHOW, INCOMING)

    assert set(merged["providers"]) == {"alcf-metis", "openai", "alcf-tara"}
    assert merged["server"]["port"] == 18765
    assert merged["config_version"] == 6
    assert merged["extensions"]["install"] == ["argonne:argo", "argonne:alcf"]
    assert "new" in merged["models"]
    assert merged["models"]["only-openai"] == "openai"
    assert skipped == ["only-openai"]


def test_merge_uses_gateway_references_to_keep_a_routed_model() -> None:
    """A model whose routing names a foreign provider stays the other vendor's."""
    show = {
        "document": {
            "providers": {
                "alcf-metis": {"shim": "alcf_metis--chat_completions"},
                "openai": {"shim": "chat_completions"},
            },
            "models": {
                "m": {
                    "provider": "alcf-metis",
                    "routing": {"rules": [{"use": "openai"}]},
                }
            },
        },
        "references": {
            "model_to_providers": {"m": ["alcf-metis", "openai"]},
            "provider_to_models": {
                "alcf-metis": ["m"],
                "openai": ["m"],
            },
            "model_lanes": {"m": [{"provider": "alcf-metis", "upstream_model": None}]},
            "routing_rules": {
                "m": [{"action": "use", "provider": "openai"}],
            },
        },
    }
    merged, skipped = config.merge_document(
        show,
        {
            "providers": {"alcf-tara": {"shim": "alcf_tara--chat_completions"}},
            "models": {"m": {"providers": [{"name": "alcf-tara"}]}},
        },
    )
    assert skipped == ["m"]
    assert merged["models"]["m"]["routing"]["rules"] == [{"use": "openai"}]


def test_merge_requires_references_to_protect_an_existing_model() -> None:
    """A missing references block must not look like an unowned model."""
    existing = {
        "providers": {
            "alcf-metis": {"shim": "alcf_metis--chat_completions"},
            "openai": {"shim": "chat_completions"},
        },
        "models": {"m": "openai"},
    }
    incoming = {
        "providers": {"alcf-tara": {"shim": "alcf_tara--chat_completions"}},
        "models": {"m": {"providers": [{"name": "alcf-tara"}]}},
    }
    for show in (
        existing,
        {"document": existing},
        {"document": existing, "references": {}},
    ):
        with pytest.raises(config.ConfigError, match="model_to_providers"):
            config.merge_document(show, incoming)

    merged, skipped = config.merge_document(
        existing, incoming, {"model_to_providers": {"m": ["openai"]}}
    )
    assert skipped == ["m"]
    assert merged["models"]["m"] == "openai"


def test_a_provider_name_owned_by_another_vendor_is_refused() -> None:
    existing = {"providers": {"alcf-metis": {"shim": "chat_completions"}}}
    incoming = {"providers": {"alcf-metis": {"shim": "alcf_metis--chat_completions"}}}
    with pytest.raises(config.ConfigError):
        config.merge_document(existing, incoming)


def test_write_document_sends_a_patch_to_the_gateway(monkeypatch, tmp_path: Path) -> None:
    """The extension never writes the file: it hands a patch to the gateway."""
    path = _write(tmp_path, EXISTING)
    patches: list[dict] = []

    monkeypatch.setattr(config, "_gw_show", lambda p, **_kw: _SHOW)
    monkeypatch.setattr(config, "_gw_version", lambda: 6)
    monkeypatch.setattr(
        config,
        "_gw_apply",
        lambda patch, p, **_kw: patches.append(patch) or {"ok": True},
    )

    merged, skipped = config.write_document(path, INCOMING, source="test")
    assert merged is True
    assert skipped == ["only-openai"]
    patch = patches[0]
    assert patch["providers"]["alcf-tara"]["shim"] == "alcf_tara--chat_completions"
    # Another vendor's entry survives: the patch simply does not name it.
    assert "openai" not in patch["providers"]
    assert "only-openai" not in patch["models"]
    assert "new" in patch["models"]
    assert patch["config_version"] == 6


def test_a_fresh_config_asks_the_gateway_for_its_config_version(
    monkeypatch, tmp_path: Path
) -> None:
    path = tmp_path / "config.jsonc"
    patches: list[dict] = []
    monkeypatch.setattr(
        config,
        "_gw_show",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            AssertionError("a fresh write must not read the config")
        ),
    )
    monkeypatch.setattr(config, "_gw_version", lambda: 6)
    monkeypatch.setattr(
        config,
        "_gw_apply",
        lambda patch, p, **_kw: patches.append(patch) or {"ok": True},
    )

    merged, skipped = config.write_document(path, INCOMING, source="test")

    assert merged is False
    assert skipped == []
    assert patches[0]["config_version"] == 6
    assert patches[0]["providers"]["alcf-tara"]["shim"] == "alcf_tara--chat_completions"


def test_a_forced_replace_asks_the_gateway_to_replace(monkeypatch, tmp_path: Path) -> None:
    path = _write(tmp_path, EXISTING)
    calls: list[dict] = []

    def fake_apply(patch, p, **kw):
        calls.append({"patch": patch, **kw})
        return {"ok": True}

    monkeypatch.setattr(
        config,
        "_gw_show",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            AssertionError("--force must not read the existing config")
        ),
    )
    monkeypatch.setattr(config, "_gw_version", lambda: 6)
    monkeypatch.setattr(config, "_gw_apply", fake_apply)

    merged, _ = config.write_document(path, INCOMING, source="test", force=True)
    assert merged is False
    assert calls[0]["replace"] is True
    # The patch names only this extension's entries; --replace drops the rest.
    assert "openai" not in calls[0]["patch"]["providers"]
    assert calls[0]["patch"]["config_version"] == 6


def test_force_replaces_an_unreadable_existing_config(monkeypatch, tmp_path: Path) -> None:
    path = _write(tmp_path, "not json {")
    monkeypatch.setattr(
        config,
        "_gw_show",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            AssertionError("--force must not read the existing config")
        ),
    )
    monkeypatch.setattr(config, "_gw_version", lambda: 6)
    monkeypatch.setattr(config, "_gw_apply", lambda patch, p, **_kw: {"ok": True})

    merged, skipped = config.write_document(path, INCOMING, source="test", force=True)

    assert merged is False
    assert skipped == []


def test_a_gateway_refusal_becomes_a_config_error(monkeypatch, tmp_path: Path) -> None:
    path = _write(tmp_path, EXISTING)
    monkeypatch.setattr(config, "_gw_show", lambda p, **_kw: _SHOW)
    monkeypatch.setattr(config, "_gw_version", lambda: 6)
    monkeypatch.setattr(
        config,
        "_gw_apply",
        lambda patch, p, **_kw: {"ok": False, "errors": ["provider 'x': unknown shim"]},
    )
    with pytest.raises(config.ConfigError, match="unknown shim"):
        config.write_document(path, INCOMING, source="test")


def test_gateway_failures_become_config_errors(monkeypatch, tmp_path: Path) -> None:
    path = _write(tmp_path, EXISTING)

    def missing(*_args, **_kwargs):
        raise RuntimeError("gateway not installed")

    monkeypatch.setattr(config, "_gw_show", missing)
    with pytest.raises(config.ConfigError, match="gateway not installed"):
        config.load_document(path)

    monkeypatch.setattr(config, "_gw_show", lambda p, **_kw: _SHOW)
    monkeypatch.setattr(config, "_gw_apply", missing)
    with pytest.raises(config.ConfigError, match="gateway not installed"):
        config.write_document(path, INCOMING, source="test")

    monkeypatch.setattr(config, "_gw_version", missing)
    with pytest.raises(config.ConfigError, match="config version"):
        config.write_document(tmp_path / "new.jsonc", INCOMING, source="test")


def test_a_real_gateway_apply_keeps_a_skipped_model_and_merges(
    monkeypatch, tmp_path: Path
) -> None:
    """The patch/merge contract holds against the pinned gateway subprocess."""
    from llm_rosetta_ext.alcf import commands, gateway

    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))
    path = _write(tmp_path, EXISTING)

    merged, skipped = config.write_document(path, INCOMING, source="test")

    assert merged is True
    assert skipped == ["only-openai"]
    shown = gateway.config_show(path)
    assert shown["migration_pending"] is False
    assert shown["document"]["config_version"] == 6
    assert shown["document"]["models"]["only-openai"] == "openai"
    assert "new" in shown["document"]["models"]
    assert "alcf-tara" in shown["document"]["providers"]
    assert "openai" in shown["document"]["providers"]
    state_dir = shown["provider_state"]["alcf-metis"]["auth_state_dir"]
    assert Path(state_dir) == tmp_path / "data" / "shim-auth" / "alcf-metis"
    assert commands._auth_context("alcf-metis", shown).state_dir == state_dir
