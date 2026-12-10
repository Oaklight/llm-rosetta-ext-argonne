"""Argo (Argonne): provider shims, the tunnel-aware credential exchange (auth.py), the ``llm-rosetta argo tunnel`` command (commands.py, tunnel.py), and the ``migrate``/``config`` commands that move an old argo-proxy deployment onto the gateway (migrate.py, config.py).

The folder is the package, imported as ``llm_rosetta_ext.argo``; it holds the
shim tree (``provider.yaml`` and the lane folders) and the sidecars the loader
reads.
"""

from __future__ import annotations

__all__ = ["__version__"]
__version__ = "0.5.2"
