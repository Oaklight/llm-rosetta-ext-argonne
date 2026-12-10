"""AskSage: provider shims for five lanes, the account-key to access-token exchange (auth.py), and the `migrate`/`config` commands that move an old asksage-proxy deployment onto the gateway.

The folder is the package, imported as ``llm_rosetta_ext.asksage``; it holds the
shim tree (``provider.yaml`` and the lane folders) and the sidecars the loader
reads.
"""

from __future__ import annotations

__all__ = ["__version__"]
__version__ = "0.5.5"
