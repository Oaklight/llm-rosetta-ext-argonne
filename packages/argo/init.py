"""``llm-rosetta argo init``: create a gateway config interactively.

This is the replacement for the old ``argo-proxy config init`` wizard.  It
asks for the few facts the Argo lanes need (the ANL account, where to listen,
the API base and an optional tunnel URL), builds the document with the same
builder the migration uses, and writes it once.

The command never touches the old YAML and never starts anything.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from . import migrate

#: Ask ``prompt`` and return the answer, or *default* when it is blank.
Ask = Callable[[str, "str | None"], str]


class InitError(RuntimeError):
    """The answers cannot produce a config."""


def _prompt(prompt: str, default: str | None) -> str:
    suffix = f" [{default}]" if default else ""
    while True:
        value = input(f"{prompt}{suffix}: ").strip()
        if value:
            return value
        if default is not None:
            return default
        print("A value is required.")


def build_parser() -> argparse.ArgumentParser:
    """Return the ``llm-rosetta argo init`` parser."""
    parser = argparse.ArgumentParser(
        prog="llm-rosetta argo init",
        description=(
            "Create a gateway config for the Argo lanes, asking for the account "
            "and the server settings. Writes once; never edits an existing file "
            "unless --force is given."
        ),
    )
    parser.add_argument("--user", help="ANL account name (the Argo API key)")
    parser.add_argument("--host", help="bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, help="bind port (default: 44497)")
    parser.add_argument("--base-url", help="Argo API base URL")
    parser.add_argument(
        "--model", help="default chat model, offered on all three Argo lanes"
    )
    parser.add_argument(
        "--proxy",
        help="tunnel URL written to every provider (the Argo tunnel's proxy-url)",
    )
    parser.add_argument(
        "--output",
        "-o",
        help=f"where to write (default: {migrate.default_config_path()})",
    )
    parser.add_argument(
        "--force", action="store_true", help="overwrite an existing output file"
    )
    parser.add_argument(
        "--no-input",
        action="store_true",
        help="never prompt; use flags and defaults (--user is then required)",
    )
    return parser


def collect(args: argparse.Namespace, ask: Ask) -> dict[str, Any]:
    """Return the legacy-shaped mapping the shared builder consumes.

    Raises:
        InitError: No account was supplied and prompting is disabled.
    """
    if args.no_input:
        if not args.user:
            raise InitError("--no-input needs --user")

        def answer(_prompt: str, default: str | None) -> str:
            return default or ""

    else:
        answer = ask

    user = args.user or answer("ANL account name", None).strip()
    if not user:
        raise InitError("the ANL account name is required")

    host = (
        args.host
        or answer("Listen address", migrate.DEFAULT_HOST)
        or migrate.DEFAULT_HOST
    )
    try:
        port = args.port or int(answer("Listen port", "44497") or 44497)
    except ValueError as exc:
        raise InitError("the listen port must be a number") from exc
    base_url = (
        args.base_url
        or answer("Argo API base URL", migrate.DEFAULT_BASE_URL)
        or migrate.DEFAULT_BASE_URL
    )
    model = args.model
    if model is None and not args.no_input:
        model = answer("Default chat model (blank for none)", "") or ""
    proxy = args.proxy
    if proxy is None and not args.no_input:
        proxy = answer("Tunnel proxy URL (blank for direct)", "") or ""

    return {
        "config_version": "3",
        "user": user.strip(),
        "host": host,
        "port": port,
        "argo_base_url": base_url,
        "default_chat_model": model,
        "proxy": proxy,
    }


def main(
    argv: Sequence[str] | None = None,
    *,
    ask: Ask | None = None,
) -> int:
    """Ask, build, write, and print the command that serves the document."""
    args = build_parser().parse_args(None if argv is None else list(argv))
    if not args.no_input and not sys.stdin.isatty():  # pragma: no cover - tty
        print(
            "stdin is not a terminal; pass --user and --no-input for a scripted run.",
            file=sys.stderr,
        )
        return 2
    try:
        legacy = collect(args, ask or _prompt)
        document = migrate.build_document(legacy)
    except (InitError, migrate.MigrationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    proxy = str(legacy.get("proxy") or "").strip()
    if proxy:
        for provider in document["providers"].values():
            provider["proxy"] = proxy

    destination = (
        Path(args.output).expanduser() if args.output else migrate.default_config_path()
    )
    text = migrate.render(
        document, source="user answers", generator="llm-rosetta argo init"
    )
    if not migrate.write(destination, text, force=args.force):
        print(f"{destination} exists; pass --force to replace it", file=sys.stderr)
        return 2

    print(f"wrote {destination}")
    print("start it with:")
    print(f"  {migrate.start_command(destination)}")
    if not proxy:
        print(
            "off-site: run `llm-rosetta argo tunnel auth` and set each provider's "
            "`proxy` to the `llm-rosetta argo tunnel proxy-url` value, or re-run "
            "with --proxy.",
            file=sys.stderr,
        )
    return 0


__all__ = ["Ask", "InitError", "build_parser", "collect", "main"]
