"""The ``llm-rosetta alcf`` commands.

``init`` folds the cluster lanes into the gateway's one ``config.jsonc``,
``config`` shows or edits only the ALCF part, ``login`` runs the Globus sign-in
the shim already ships (``auth.py``), and ``models`` lists what each cluster
serves.  There is no per-vendor config file.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from llm_rosetta.contracts.auth import (
    AuthContext,
    AuthExchangeError,
    InteractiveSetupRequired,
)

from . import config as _config
from .auth import AlcfGlobus
from .gateway import credential as _gw_credential
from .model_utils import make_alcf_model_list_transform

#: One entry per cluster.  ``models_path`` is the cluster's catalogue; the
#: transform keeps the framework this lane serves.
CLUSTERS: dict[str, dict[str, str]] = {
    "metis": {
        "shim": "alcf_metis--chat_completions",
        "framework": "api",
        "models_path": "https://inference-api.alcf.anl.gov/resource_server/metis/models",
    },
    "minerva": {
        "shim": "alcf_minerva--chat_completions",
        "framework": "api",
        "models_path": "https://inference-api.alcf.anl.gov/resource_server/minerva/models",
    },
    "sophia": {
        "shim": "alcf_sophia--chat_completions",
        "framework": "vllm",
        "models_path": "https://inference-api.alcf.anl.gov/resource_server/sophia/models",
    },
    "tara": {
        "shim": "alcf_tara--chat_completions",
        "framework": "api",
        "models_path": "https://inference-api.alcf.anl.gov/resource_server/tara/models",
    },
}
ORDER = ("metis", "minerva", "sophia", "tara")
#: The extension index and the selectors the gateway installs on start.
EXTENSIONS = {"sources": ["argonne"], "install": ["argonne:alcf"]}
HTTP_TIMEOUT = 30.0
MAX_BYTES = 4 * 1024 * 1024


class CommandError(RuntimeError):
    """The command cannot continue."""


class NotSignedIn(CommandError):
    """No usable Globus grant exists yet."""


def provider_name(cluster: str) -> str:
    """Return the provider entry name this command writes for *cluster*."""
    return f"alcf-{cluster}"


def _auth_state_dir(provider: str, document: Mapping[str, Any] | None) -> Path:
    """Return the record directory the gateway uses for *provider*.

    The gateway resolves ``server.data_dir`` (``<ROOT>/data`` by default) and
    appends ``shim-auth/<slug>``.  This mirrors that without importing the
    gateway or core's private path module.
    """
    base: Path | None = None
    if isinstance(document, Mapping):
        server = document.get("server")
        if isinstance(server, Mapping):
            value = server.get("data_dir")
            if isinstance(value, str) and value.strip():
                base = Path(value).expanduser()
    if base is None:
        base = _config.default_config_path().parent / "data"
    elif not base.is_absolute():
        base = _config.default_config_path().parent / base
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", provider).lstrip(".") or "provider"
    return base / "shim-auth" / slug


def _load_config(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    return _config.load_document(path)


def _configured_providers(document: Mapping[str, Any]) -> dict[str, str]:
    """Map cluster -> configured provider name, from the shims in *document*."""
    found: dict[str, str] = {}
    providers = document.get("providers")
    if not isinstance(providers, Mapping):
        return found
    for name, entry in providers.items():
        if not isinstance(entry, Mapping):
            continue
        shim = entry.get("shim") or entry.get("type")
        for cluster, spec in CLUSTERS.items():
            if shim == spec["shim"] and cluster not in found:
                found[cluster] = name
    return found


def _parse_models(values: Sequence[str] | None) -> dict[str, list[str]]:
    """Parse ``--model CLUSTER:ID`` into cluster -> ids."""
    assigned: dict[str, list[str]] = {}
    for raw in values or ():
        cluster, separator, model = raw.partition(":")
        cluster = cluster.strip().lower()
        model = model.strip()
        if not separator or cluster not in CLUSTERS or not model:
            raise CommandError(
                f"--model expects CLUSTER:ID with a known cluster, got {raw!r}"
            )
        assigned.setdefault(cluster, []).append(model)
    return assigned


def _build_document(
    clusters: Sequence[str], model_ids: Mapping[str, Sequence[str]]
) -> dict[str, Any]:
    """Return the ALCF-only document for *clusters* and their models."""
    providers = {
        provider_name(cluster): {"shim": CLUSTERS[cluster]["shim"]}
        for cluster in clusters
    }
    lanes: dict[str, list[str]] = {}
    for cluster in clusters:
        for model in model_ids.get(cluster, ()):
            names = lanes.setdefault(model, [])
            name = provider_name(cluster)
            if name not in names:
                names.append(name)
    models = {
        model: {"providers": [{"name": name} for name in names]}
        for model, names in lanes.items()
    }
    return {
        "extensions": EXTENSIONS,
        "providers": providers,
        "models": models,
    }


def _get_json(url: str, token: str) -> Any:
    """GET *url* with a bearer token and return the decoded JSON body."""
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            body = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            raw = exc.read(512).decode("utf-8", "replace").strip()
            detail = " ".join(raw.split())[:300]
        except Exception:  # noqa: BLE001 - the status alone is still useful
            pass
        suffix = f": {detail}" if detail else ""
        raise CommandError(f"HTTP {exc.code} from {url}{suffix}") from None
    except (urllib.error.URLError, OSError) as exc:
        raise CommandError(f"cannot reach {url}: {exc}") from None
    if len(body) > MAX_BYTES:
        raise CommandError(f"the response from {url} is too large")
    try:
        return json.loads(body)
    except ValueError as exc:
        raise CommandError(f"{url} did not return JSON: {exc}") from None


def fetch_models(
    cluster: str,
    provider: str | None = None,
    document: Mapping[str, Any] | None = None,
) -> list[str]:
    """Return the model ids *cluster* serves, signing the request with Globus.

    Raises:
        NotSignedIn: No usable grant exists for this provider.
        CommandError: The catalogue could not be read.
    """
    name = provider or provider_name(cluster)
    ctx = AuthContext(
        provider=name,
        state_dir=str(_auth_state_dir(name, document)),
    )
    exchange = AlcfGlobus()
    if exchange.needs_interactive_setup(ctx):
        raise NotSignedIn(
            f"no ALCF sign-in for {name!r}; run `llm-rosetta alcf login` first"
        )
    try:
        token = asyncio.run(exchange.credential(ctx))
    except (InteractiveSetupRequired, AuthExchangeError) as exc:
        raise NotSignedIn(str(exc)) from None
    body = _get_json(CLUSTERS[cluster]["models_path"], token)
    if not isinstance(body, list):
        raise CommandError(
            f"{CLUSTERS[cluster]['models_path']} did not return a model array"
        )
    transform = make_alcf_model_list_transform(CLUSTERS[cluster]["framework"])
    ids, _ = transform([entry for entry in body if isinstance(entry, dict)])
    return ids


# ---------------------------------------------------------------------------
# init
# ---------------------------------------------------------------------------


def _init_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="llm-rosetta alcf init",
        description=(
            "Add the ALCF cluster lanes to the gateway config. Merges into the "
            "ROOT config.jsonc; --force replaces it."
        ),
    )
    parser.add_argument(
        "--cluster",
        action="append",
        choices=ORDER,
        default=None,
        help="cluster to add; repeat for several (default: all four)",
    )
    parser.add_argument(
        "--models",
        "--model",
        dest="model",
        action="append",
        default=None,
        metavar="CLUSTER:ID",
        help="model id to declare on a cluster; repeat as needed (default: none)",
    )
    parser.add_argument(
        "--output",
        "-o",
        help=f"where to write (default: {_config.default_config_path()})",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace an existing config instead of merging into it",
    )
    return parser


def _cmd_init(argv: Sequence[str] | None = None) -> int:
    """Add the ALCF providers and models to the gateway config."""
    args = _init_parser().parse_args(argv)
    clusters = list(dict.fromkeys(args.cluster or ORDER))
    try:
        assigned = _parse_models(args.model)
    except CommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    destination = (
        Path(args.output).expanduser()
        if args.output
        else _config.default_config_path()
    )
    incoming = _build_document(clusters, assigned)
    try:
        # With --force the old document is replaced, so it need not be readable.
        document = {} if args.force else _load_config(destination)
        merged, skipped = _config.write_document(
            destination,
            incoming,
            source="ALCF clusters",
            generator="llm-rosetta alcf init",
            force=args.force,
        )
    except (_config.ConfigError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(f"wrote {destination}" + (" (merged)" if merged else ""))
    for name in skipped:
        print(
            f"kept model {name!r}: it belongs to another vendor",
            file=sys.stderr,
        )
    if not incoming["models"]:
        print(
            "no models declared; run `llm-rosetta alcf models` to list them, "
            "then pass --model CLUSTER:ID or add them in the admin panel.",
            file=sys.stderr,
        )
    signed_in = any(
        not AlcfGlobus().needs_interactive_setup(
            AuthContext(
                provider=provider_name(cluster),
                state_dir=str(
                    _auth_state_dir(provider_name(cluster), document)
                ),
            )
        )
        for cluster in clusters
    )
    if not signed_in:
        print("sign in with: llm-rosetta alcf login", file=sys.stderr)
    return 0


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------


def _config_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="llm-rosetta alcf config",
        description=(
            "Show or edit only the ALCF providers and models of a gateway "
            "config. Other providers in the same file are never shown."
        ),
    )
    parser.add_argument(
        "config",
        nargs="?",
        help=f"config path (default: {_config.default_config_path()})",
    )
    parser.add_argument("--path", action="store_true", help="print the path and exit")
    parser.add_argument(
        "--show",
        action="store_true",
        help="print the path and the ALCF subset (the default)",
    )
    parser.add_argument(
        "--edit", action="store_true", help="open the document in $EDITOR"
    )
    return parser


def _cmd_config(argv: Sequence[str] | None = None) -> int:
    """Print, locate or edit the ALCF part of the gateway config."""
    args = _config_parser().parse_args(argv)
    path = (
        Path(args.config).expanduser()
        if args.config
        else _config.default_config_path()
    )

    if args.path:
        print(path)
        return 0 if path.is_file() else 2

    if not path.is_file():
        print(
            f"no config at {path}; create one with:\n"
            "  llm-rosetta alcf init",
        )
        return 2

    try:
        document = _config.load_document(path)
    except _config.ConfigError as exc:
        print(f"cannot read {path}: {exc}")
        return 2

    view, foreign, mixed = _config.subset(document)

    if args.edit:
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
        return subprocess.call([editor, str(path)])

    print(f"# {path}")
    notes = [
        f"// alcf view: {len(view['providers'])} provider(s), "
        f"{len(view['models'])} model(s)"
    ]
    if foreign:
        notes.append(f"// {len(foreign)} other provider(s) are not shown")
    if mixed:
        notes.append(
            f"// {mixed} model(s) mixing ALCF and other providers are not shown"
        )
    for note in notes:
        print(note)
    print(json.dumps(view, indent=2))
    return 0


# ---------------------------------------------------------------------------
# login
# ---------------------------------------------------------------------------


def _login_provider(explicit: str | None, document: Mapping[str, Any]) -> str:
    if explicit:
        return explicit
    configured = _configured_providers(document)
    for cluster in ORDER:
        if cluster in configured:
            return configured[cluster]
    return provider_name(ORDER[0])


def _login_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="llm-rosetta alcf login",
        description=(
            "Run the Globus sign-in and store the grant where the gateway "
            "reads it. One grant serves every ALCF cluster."
        ),
    )
    parser.add_argument(
        "--provider",
        help="provider entry to sign in (default: the first configured ALCF provider)",
    )
    return parser


def _cmd_login(argv: Sequence[str] | None = None) -> int:
    """Sign in through the gateway, which is the only writer of login state.

    This is a convenience wrapper: the sign-in itself, where the record is
    stored and how it is refreshed, belongs to
    ``llm-rosetta gateway credential``.
    """
    args = _login_parser().parse_args(argv)
    path = _config.default_config_path()
    if not path.is_file():
        print(
            f"Sign-in failed: no config at {path}; run `llm-rosetta alcf init` first",
            file=sys.stderr,
        )
        return 1
    try:
        document = _load_config(path)
        name = _login_provider(args.provider, document)
        result = _gw_credential(name, path)
    except (_config.ConfigError, RuntimeError) as exc:
        print(f"Sign-in failed: {exc}", file=sys.stderr)
        return 1
    if not result.get("ok"):
        detail = str(result.get("error") or result.get("stderr") or "").strip()
        hint = ""
        if "Unknown provider" in detail:
            hint = "; run `llm-rosetta alcf init` first"
        print(
            f"Sign-in failed: {detail or 'the gateway refused the sign-in'}{hint}",
            file=sys.stderr,
        )
        return 1
    print(f"Provider: {name}")
    return 0


# ---------------------------------------------------------------------------
# models
# ---------------------------------------------------------------------------


def _models_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="llm-rosetta alcf models",
        description="List the models each ALCF cluster serves.",
    )
    parser.add_argument(
        "--cluster",
        action="append",
        choices=ORDER,
        default=None,
        help="cluster to query; repeat for several (default: all four)",
    )
    parser.add_argument(
        "--json", action="store_true", help="print one JSON object instead of a list"
    )
    return parser


def _cmd_models(argv: Sequence[str] | None = None) -> int:
    """List the models each selected cluster serves."""
    args = _models_parser().parse_args(argv)
    try:
        document = _load_config(_config.default_config_path())
    except (_config.ConfigError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    configured = _configured_providers(document)
    clusters = list(dict.fromkeys(args.cluster)) if args.cluster else list(ORDER)

    result: dict[str, list[str]] = {}
    failed = False
    for cluster in clusters:
        try:
            result[cluster] = fetch_models(
                cluster, configured.get(cluster), document=document
            )
        except (NotSignedIn, CommandError) as exc:
            print(f"{cluster}: {exc}", file=sys.stderr)
            failed = True

    if not result:
        return 2
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for cluster in clusters:
            if cluster not in result:
                continue
            print(f"{cluster}:")
            for model in result[cluster]:
                print(f"  {model}")
    return 1 if failed else 0


def _guard(action, argv: Sequence[str] | None) -> int:
    """Run *action*, turning Ctrl+C into the conventional 130 exit."""
    try:
        return action(argv)
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130


def init(argv: Sequence[str] | None = None) -> int:
    """Add the ALCF providers and models to the gateway config."""
    return _guard(_cmd_init, argv)


def config(argv: Sequence[str] | None = None) -> int:
    """Print, locate or edit the ALCF part of the gateway config."""
    return _guard(_cmd_config, argv)


def login(argv: Sequence[str] | None = None) -> int:
    """Run the Globus sign-in and print a token-free summary."""
    return _guard(_cmd_login, argv)


def models(argv: Sequence[str] | None = None) -> int:
    """List the models each selected cluster serves."""
    return _guard(_cmd_models, argv)


#: Verb to callable; ``llm-rosetta alcf <verb> ...`` calls ``<verb>(argv)``.
COMMANDS = {
    "init": init,
    "config": config,
    "login": login,
    "models": models,
}
