"""The AmSC MAG credential exchange: one PAT, two jobs.

MAG authenticates every route with the same personal access token (PAT), but
the Messages surface is the exception to the base formats' schemes: it reads
``Authorization: Bearer <PAT>`` and answers 401 to ``x-api-key`` (measured
2026-12-11).  The Messages leaf therefore declares
``connection.auth_header: Authorization`` and this exchange returns the
prefixed value for that lane, the raw PAT for every other lane (their base
scheme adds ``Bearer`` or ``x-goog-api-key`` itself).

The exchange also carries the provider form's **Allocated providers** value
into ``AMSC_PROVIDERS`` for the model-list hook.  The model-list transform
never sees the provider entry, but it runs in the same gateway process and
reads ``os.environ``.  This is the extension-only bridge between the auth page
and the fetched catalogue: no gateway or core change is involved.

The value is account-wide (a project's allocations do not differ per lane), so
the exchange merges every configured provider's value; ``*`` means "no
filter".  A fresh process starts from the environment as it was.
"""

from __future__ import annotations

import os
from typing import Any

from llm_rosetta.contracts.auth import AuthContext, AuthExchangeError

__all__ = ["EXCHANGE"]

#: The variable the model-list filter reads.  Kept in step with
#: ``model_utils.PROVIDERS_ENV``; the two modules cannot share a constant
#: because this file is executed outside the extension package.
PROVIDERS_ENV = "AMSC_PROVIDERS"

_ALL = "*"


def _is_messages(config: Any) -> bool:
    """Whether *config* names the Anthropic Messages lane."""
    if not isinstance(config, dict):
        return False
    shim = config.get("shim") or config.get("type") or ""
    return shim == "messages" or str(shim).endswith("--messages")


class _MagExchange:
    """Return the PAT in the header shape each lane needs, and record allocations."""

    kind = "pat"
    consumes_key = True

    def __init__(self) -> None:
        #: provider name -> frozenset of allowed keys, or ``"*"`` for all.
        self._providers: dict[str, frozenset[str] | str] = {}
        self._baseline: str | None = None
        self._managed = False

    def _remember(self, provider: str, config: Any) -> None:
        """Record one provider's form value and republish the merged set."""
        fields = config.get("auth_fields") if isinstance(config, dict) else None
        raw = fields.get("providers") if isinstance(fields, dict) else None
        if not isinstance(raw, str) or not raw.strip():
            self._providers.pop(provider, None)
            self._apply()
            return
        value = raw.strip()
        if value == _ALL:
            self._providers[provider] = _ALL
        else:
            names = frozenset(
                token.strip().lower().lstrip("@")
                for token in value.split(",")
                if token.strip()
            )
            if names:
                self._providers[provider] = names
            else:
                self._providers.pop(provider, None)
        self._apply()

    def _apply(self) -> None:
        """Write the union of the recorded values to the process environment."""
        if not self._managed:
            self._managed = True
            self._baseline = os.environ.get(PROVIDERS_ENV)
        if not self._providers:
            if self._baseline is None:
                os.environ.pop(PROVIDERS_ENV, None)
            else:
                os.environ[PROVIDERS_ENV] = self._baseline
            return
        if any(value == _ALL for value in self._providers.values()):
            os.environ[PROVIDERS_ENV] = _ALL
            return
        merged: set[str] = set()
        for value in self._providers.values():
            if isinstance(value, frozenset):
                merged.update(value)
        if merged:
            os.environ[PROVIDERS_ENV] = ",".join(sorted(merged))
        else:
            os.environ.pop(PROVIDERS_ENV, None)

    def needs_interactive_setup(self, ctx: AuthContext) -> bool:
        """Never ask for a sign-in; a missing PAT fails when a request runs."""
        return False

    def setup_state_is_authoritative(self, ctx: AuthContext) -> bool:
        """There is no vendor-side sign-in that could be mistaken for absence."""
        return True

    def account_id(self, ctx: AuthContext) -> str | None:
        """MAG does not expose an account identity to the shim."""
        return None

    async def credential(self, ctx: AuthContext) -> str:
        """Return the header value this lane needs for the operator's PAT.

        Args:
            ctx: The gateway context.  ``input_key`` is the PAT; ``config`` is
                the provider entry, including ``auth_fields``.

        Returns:
            ``Bearer <PAT>`` for the Messages lane, the raw PAT otherwise.

        Raises:
            AuthExchangeError: No PAT was configured.
        """
        self._remember(ctx.provider, ctx.config)
        token = (ctx.input_key or "").strip()
        if not token:
            raise AuthExchangeError(
                "AmSC MAG needs a personal access token: paste the PAT into the "
                "provider's API key or export AMSC_TOKEN"
            )
        if _is_messages(ctx.config):
            if token.lower().startswith("bearer "):
                return token
            return f"Bearer {token}"
        return token

    def describe(self, ctx: AuthContext) -> dict[str, Any] | None:
        """Describe the configured credential without returning it."""
        return {"kind": self.kind} if ctx.input_key else None

    def install(self, ctx: AuthContext, record: Any) -> dict[str, Any]:
        """Refuse a credential record; a MAG PAT is entered as the API key."""
        raise AuthExchangeError(
            "AmSC MAG has no sign-in to install: enter the PAT as the API key"
        )


EXCHANGE = _MagExchange()
