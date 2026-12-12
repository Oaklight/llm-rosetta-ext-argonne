"""AmSC MAG: shims for the American Science Cloud Model Access Gateway.

The folder is the package, imported as ``llm_rosetta_ext.amsc``; it holds the
shim tree (``provider.yaml`` and the lane folders), the shared model-string
helpers (``model_utils.py``) and the vendor credential exchange (``auth.py``),
which also carries the provider form's allocation list to ``model_utils``.
"""

from __future__ import annotations

__all__ = ["__version__"]
__version__ = "0.1.0"
