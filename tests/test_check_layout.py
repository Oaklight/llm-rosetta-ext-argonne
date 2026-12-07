"""The layout check's version rule."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_layout = _load("check_layout")


def _package(root: Path, version: str, init_version: str, pyproject_version: str) -> Path:
    folder = root / "packages" / "demo"
    folder.mkdir(parents=True)
    (folder / "plugin.yaml").write_text(
        f"id: demo\nversion: {version}\n", encoding="utf-8"
    )
    (folder / "pyproject.toml").write_text(
        f'[project]\nversion = "{pyproject_version}"\n'
        f'requires-python = "{check_layout.CORE_PYTHON_FLOOR}"\n',
        encoding="utf-8",
    )
    (folder / "README.md").write_text("demo\n", encoding="utf-8")
    (folder / "tests").mkdir()
    (folder / "__init__.py").write_text(
        f'__version__ = "{init_version}"\n', encoding="utf-8"
    )
    return folder


def test_equal_versions_pass(tmp_path: Path):
    _package(tmp_path, "1.2.3", "1.2.3", "1.2.3")
    assert check_layout.problems(tmp_path) == []


def test_a_drifting_init_version_fails(tmp_path: Path):
    _package(tmp_path, "1.2.3", "1.2.2", "1.2.3")
    problems = check_layout.problems(tmp_path)
    assert len(problems) == 1
    assert "version must match" in problems[0]
    assert "__init__.py='1.2.2'" in problems[0]


def test_a_missing_version_fails(tmp_path: Path):
    folder = _package(tmp_path, "1.2.3", "1.2.3", "1.2.3")
    (folder / "plugin.yaml").write_text("id: demo\n", encoding="utf-8")
    problems = check_layout.problems(tmp_path)
    assert len(problems) == 1
    assert "plugin.yaml='missing'" in problems[0]
