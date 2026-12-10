"""The ``llm-rosetta argo`` commands."""

from __future__ import annotations

from collections.abc import Sequence

from . import config as _config
from . import init as _init
from . import migrate as _migrate
from . import tunnel as _tunnel


def tunnel(argv: Sequence[str] | None = None) -> int:
    """Open and manage the SSH tunnel to the Argo endpoint."""
    return _tunnel.main(argv, prog="llm-rosetta argo tunnel")


def init(argv: Sequence[str] | None = None) -> int:
    """Create a gateway config for the Argo lanes, interactively."""
    return _init.main(argv)


def migrate(argv: Sequence[str] | None = None) -> int:
    """Translate a legacy argo-proxy config into a gateway config."""
    return _migrate.main(argv)


def config(argv: Sequence[str] | None = None) -> int:
    """Show, locate or edit the migrated gateway config."""
    return _config.main(argv)


#: Verb to callable; ``llm-rosetta argo tunnel ...`` calls ``tunnel(argv)``.  The
#: standalone ``scripts/argo-tunnel.py`` runs the same code under its own name.
COMMANDS = {
    "tunnel": tunnel,
    "init": init,
    "migrate": migrate,
    "config": config,
}
