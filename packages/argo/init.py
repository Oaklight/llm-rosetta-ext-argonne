"""``llm-rosetta argo init``: create a gateway config interactively.

This is the replacement for the old ``argo-proxy config init`` wizard.  It
asks for the few facts the Argo lanes need (the ANL account, the API base and
an optional tunnel URL), builds the document with the same builder the
migration uses, and writes it once.

The listening address and port are not part of it: they belong to the gateway
that serves the document, not to the Argo lanes.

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


def _default_config_help() -> str:
    """The default output path for ``--help``, without failing when absent."""
    try:
        return str(migrate.default_config_path())
    except migrate.MigrationError:
        return "<ROOT>/config.jsonc"


def build_parser() -> argparse.ArgumentParser:
    """Return the ``llm-rosetta argo init`` parser."""
    parser = argparse.ArgumentParser(
        prog="llm-rosetta argo init",
        description=(
            "Create a gateway config for the Argo lanes, asking for the account "
            "and the API settings. Merges into the ROOT config.jsonc; --force "
            "replaces it. The gateway owns the listen address."
        ),
    )
    parser.add_argument("--user", help="ANL account name (the Argo API key)")
    parser.add_argument("--base-url", help="Argo API base URL")
    parser.add_argument(
        "--models",
        "--model",
        dest="model",
        help="default chat model, offered on all three Argo lanes",
    )
    parser.add_argument(
        "--proxy",
        help="tunnel URL written to every provider (the Argo tunnel's proxy-url)",
    )
    parser.add_argument(
        "--output",
        "-o",
        help=f"where to write (default: {_default_config_help()})",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace an existing config instead of merging into it",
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

    base_url = (
        args.base_url
        or answer("Argo API base URL", migrate.DEFAULT_BASE_URL)
        or migrate.DEFAULT_BASE_URL
    )
    model = args.model or ""
    proxy = args.proxy
    if proxy is None and not args.no_input:
        proxy = answer("Tunnel proxy URL (blank for direct)", "") or ""

    return {
        "config_version": "3",
        "user": user.strip(),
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
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled; no changes written.", file=sys.stderr)
        return 130
    except (InitError, migrate.MigrationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    # The gateway decides where it listens; the Argo lanes only carry the
    # account, the base URL and the optional tunnel.  ``migrate`` keeps the
    # legacy host/port instead, because it reproduces an existing deployment.
    document.pop("server", None)

    proxy = str(legacy.get("proxy") or "").strip()
    if proxy:
        for provider in document["providers"].values():
            provider["proxy"] = proxy

    try:
        destination = (
            Path(args.output).expanduser()
            if args.output
            else migrate.default_config_path()
        )
        merged = migrate.write_document(
            destination,
            document,
            source="user answers",
            generator="llm-rosetta argo init",
            force=args.force,
        )
    except (InitError, migrate.MigrationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(f"wrote {destination}" + (" (merged)" if merged else ""))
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
