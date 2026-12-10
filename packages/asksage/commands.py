"""The ``llm-rosetta asksage`` commands."""

from __future__ import annotations

from collections.abc import Sequence

from . import config as _config
from . import init as _init
from . import migrate as _migrate


def init(argv: Sequence[str] | None = None) -> int:
    """Create a gateway config for the AskSage lanes, interactively."""
    return _init.main(argv)


def migrate(argv: Sequence[str] | None = None) -> int:
    """Translate a legacy asksage-proxy config into a gateway config."""
    return _migrate.main(argv)


def config(argv: Sequence[str] | None = None) -> int:
    """Show, locate or edit the migrated gateway config."""
    return _config.main(argv)


#: Verb to callable; ``llm-rosetta asksage migrate ...`` calls ``migrate(argv)``.
COMMANDS = {"init": init, "migrate": migrate, "config": config}
