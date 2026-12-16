"""``llm-rosetta asksage init``: create a gateway config interactively.

The AskSage equivalent of ``argo init``.  It asks for one or more account keys,
the server base URL and the upstream timeout, writes only the models the operator names
(free), and writes the document with the same builder the migration uses.

The listening address and port are not part of it: they belong to the gateway
that serves the document.

No token exchange is started here; the generated document tells the operator
that ``ASKSAGE_TOKEN_EMAIL`` is needed by the shims.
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
    """Return the ``llm-rosetta asksage init`` parser."""
    parser = argparse.ArgumentParser(
        prog="llm-rosetta asksage init",
        description=(
            "Create a gateway config for the AskSage lanes, asking for the "
            "account key, the server base URL and the upstream timeout. The "
            "gateway owns the listen address."
        ),
    )
    parser.add_argument(
        "--api-key",
        action="append",
        default=None,
        help="account key; repeat for several keys (weights are all 1)",
    )
    parser.add_argument("--base-url", help="AskSage server base URL")
    parser.add_argument(
        "--email", help="account email the AskSage API key belongs to"
    )
    parser.add_argument("--timeout", type=float, help="upstream timeout in seconds")
    parser.add_argument(
        "--models",
        "--model",
        dest="model",
        action="append",
        default=None,
        help="model id; repeat for several (default: none)",
    )
    parser.add_argument(
        "--cert-path", help="CA bundle for the upstream (SSL_CERT_FILE)"
    )
    parser.add_argument(
        "--output",
        "-o",
        help=f"where to write (default: {migrate.default_config_path()})",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace an existing config instead of merging into it",
    )
    parser.add_argument(
        "--no-probe", action="store_true", help=argparse.SUPPRESS
    )
    parser.add_argument(
        "--no-input",
        action="store_true",
        help="never prompt; use flags and defaults (--api-key is then required)",
    )
    return parser


def collect(args: argparse.Namespace, ask: Ask) -> dict[str, Any]:
    """Return the legacy-shaped mapping the shared builder consumes.

    Raises:
        InitError: No account key was supplied and prompting is disabled.
    """
    if args.no_input:
        if not args.api_key:
            raise InitError("--no-input needs --api-key")

        def answer(_prompt: str, default: str | None) -> str:
            return default or ""

    else:
        answer = ask

    keys = list(args.api_key or [])
    if not keys and not args.no_input:
        first = answer("AskSage account key", None).strip()
        if first:
            keys = [first]
    if not keys:
        raise InitError("at least one account key is required")

    base_url = (
        args.base_url
        or answer("AskSage server base URL", migrate.DEFAULT_SERVER_BASE_URL)
        or migrate.DEFAULT_SERVER_BASE_URL
    )
    try:
        timeout = args.timeout or float(
            answer("Upstream timeout (seconds)", str(migrate.DEFAULT_TIMEOUT_SECONDS))
        )
    except ValueError as exc:
        raise InitError("the timeout must be a number") from exc
    cert = args.cert_path
    if cert is None and not args.no_input:
        cert = answer("CA bundle path (blank for the system trust store)", "") or ""
    email = args.email
    if email is None and not args.no_input:
        email = answer("AskSage account email (blank to set later)", "") or ""

    return {
        "api_keys": [{"key": key.strip(), "weight": 1} for key in keys],
        "asksage_server_base_url": base_url,
        "timeout_seconds": timeout,
        "cert_path": cert,
        "email": (email or "").strip(),
    }


def _model_ids(args: argparse.Namespace, legacy: dict[str, Any]) -> list[str]:
    """Return only the models the operator named; init never probes."""
    return [str(model) for model in args.model or ()]


def main(argv: Sequence[str] | None = None, *, ask: Ask | None = None) -> int:
    """Ask, build, write, and print the command that serves it."""
    args = build_parser().parse_args(None if argv is None else list(argv))
    if not args.no_input and not sys.stdin.isatty():  # pragma: no cover - tty
        print(
            "stdin is not a terminal; pass --api-key and --no-input for a "
            "scripted run.",
            file=sys.stderr,
        )
        return 2
    try:
        legacy = collect(args, ask or _prompt)
        model_ids = _model_ids(args, legacy)
        document = migrate.build_document(legacy, model_ids)
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled; no changes written.", file=sys.stderr)
        return 130
    except (InitError, migrate.MigrationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    # The gateway decides where it listens; only the upstream timeout is ours.
    # ``migrate`` keeps the legacy host/port instead, because it reproduces an
    # existing deployment.
    server = document.get("server")
    if isinstance(server, dict):
        server.pop("host", None)
        server.pop("port", None)

    destination = (
        Path(args.output).expanduser() if args.output else migrate.default_config_path()
    )
    try:
        merged = migrate.write_document(destination, document, force=args.force)
    except (migrate.MigrationError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(f"wrote {destination}" + (" (merged)" if merged else ""))
    print("start it with:")
    print(f"  {migrate.start_command(destination, cert_path=legacy.get('cert_path'))}")
    if not model_ids:
        print(
            "no model list was declared or fetched; open the admin panel, use "
            "Fetch models, then add the ids.",
            file=sys.stderr,
        )
    if not legacy.get("email"):
        print(
            "no account email was collected; set Account email on the provider "
            "in the admin panel, or re-run with --email.",
            file=sys.stderr,
        )
    return 0


__all__ = ["Ask", "InitError", "build_parser", "collect", "main"]
