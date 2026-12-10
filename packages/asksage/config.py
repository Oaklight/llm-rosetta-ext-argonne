"""``llm-rosetta asksage config``: show, locate or edit the migrated config."""

from __future__ import annotations

import argparse
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path

from . import migrate as _migrate


def build_parser() -> argparse.ArgumentParser:
    """Return the command's parser."""
    parser = argparse.ArgumentParser(
        prog="llm-rosetta asksage config",
        description=(
            "Show the gateway config that `llm-rosetta asksage migrate` wrote."
        ),
    )
    parser.add_argument(
        "config",
        nargs="?",
        help="config path (default: ~/.config/llm-rosetta/asksage.jsonc)",
    )
    parser.add_argument("--path", action="store_true", help="print the path and exit")
    parser.add_argument(
        "--show", action="store_true", help="print the path and the document (default)"
    )
    parser.add_argument(
        "--edit", action="store_true", help="open the document in $EDITOR"
    )
    return parser


def _path(args: argparse.Namespace) -> Path:
    return (
        Path(args.config).expanduser()
        if args.config
        else _migrate.default_config_path()
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Print, locate or edit the migrated AskSage config."""
    args = build_parser().parse_args(argv)
    path = _path(args)

    if args.path:
        print(path)
        return 0 if path.is_file() else 2

    if not path.is_file():
        print(
            f"no config at {path}; create one with:\n"
            f"  llm-rosetta asksage init --output {path}\n"
            f"or migrate an old deployment with:\n"
            f"  llm-rosetta asksage migrate [legacy-config.yaml] --output {path}",
        )
        return 2

    if args.edit:
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
        return subprocess.call([editor, str(path)])

    print(f"# {path}")
    print(path.read_text(encoding="utf-8").rstrip())
    return 0


__all__ = ["build_parser", "main"]
