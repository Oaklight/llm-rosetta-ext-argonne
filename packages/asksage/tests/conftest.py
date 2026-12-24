"""Load this extension's folder in place, as core's extension loader does.

The folder is the package ``llm_rosetta_ext.asksage``.  Binding it here lets the
tests import its modules without installing the wheel, and the ``register``
fixture loads its shim tree into a clean registry.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import types
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from llm_rosetta.api import load_providers_from_dir, staging_registry
from llm_rosetta.testing import restore_registry, snapshot_registry

# The gateway localises its CLI errors from the process locale.  The tests
# below assert the English wording, so pin an English locale regardless of the
# developer's LANG (a zh_CN host otherwise fails three of them).
os.environ.setdefault("LC_ALL", "C")
os.environ.setdefault("LANG", "C")

_PACKAGES = Path(__file__).resolve().parents[2]
_FOLDER = _PACKAGES / "asksage"


def _bind_package() -> None:
    if "llm_rosetta_ext.asksage" in sys.modules:
        return
    namespace = sys.modules.setdefault("llm_rosetta_ext", types.ModuleType("llm_rosetta_ext"))
    if not hasattr(namespace, "__path__"):
        namespace.__path__ = []  # type: ignore[attr-defined]
    spec = importlib.util.spec_from_file_location(
        "llm_rosetta_ext.asksage",
        _FOLDER / "__init__.py",
        submodule_search_locations=[str(_FOLDER)],
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["llm_rosetta_ext.asksage"] = module
    spec.loader.exec_module(module)
    # Also bind it on the namespace, so a dotted path such as
    # monkeypatch.setattr("llm_rosetta_ext.asksage.x", ...) resolves.
    setattr(namespace, "asksage", module)


_bind_package()


@pytest.fixture()
def register() -> Iterator[Callable[..., None]]:
    """Return ``register(*vendors)``: load those folders into a clean registry."""
    saved = snapshot_registry()

    def _register(*vendors: str) -> None:
        with staging_registry():  # starts empty: only these vendors are present
            for vendor in vendors:
                load_providers_from_dir(_PACKAGES, only_paths=(vendor,))

    yield _register
    restore_registry(saved)


@pytest.fixture(autouse=True)
def _gateway_sees_this_extension(monkeypatch, tmp_path_factory) -> None:
    """Let the gateway subprocess load this repository's shims.

    The commands ask ``llm-rosetta gateway config …`` to read and write the
    config, and the gateway validates a provider against the shim registry.  A
    test process binds the folder by hand; the subprocess discovers extensions
    through the ``llm_rosetta_ext`` namespace, so a temporary namespace that
    symlinks every package of this repository is put on ``PYTHONPATH``.
    """
    import os

    namespace = tmp_path_factory.mktemp("ns") / "llm_rosetta_ext"
    namespace.mkdir()
    for folder in sorted(_PACKAGES.iterdir()):
        if folder.is_dir() and (folder / "plugin.yaml").is_file():
            (namespace / folder.name).symlink_to(folder)
    existing = os.environ.get("PYTHONPATH", "")
    monkeypatch.setenv(
        "PYTHONPATH",
        f"{namespace.parent}{os.pathsep}{existing}" if existing else str(namespace.parent),
    )
