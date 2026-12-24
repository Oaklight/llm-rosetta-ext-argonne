"""Recognize Ask Sage failures without reflecting its diagnostic text."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from llm_rosetta.contracts.shim import InferenceError


def inference_error(body: dict[str, Any]) -> InferenceError | None:
    """Read only top-level failures, never search generated text or tool input."""
    if isinstance(body.get("choices"), list):
        return None
    error = body.get("error")
    status = body.get("status")
    retry_after = body.get("retry_after")
    if isinstance(error, dict) and error:
        status = error.get("http_status")
        retry_after = error.get("retry_after", retry_after)
    elif not (
        type(status) is int
        and status >= 400
        and any(isinstance(body.get(k), str) for k in ("message", "response"))
    ):
        return None

    if type(status) is not int or not 400 <= status <= 599:
        status = 502
    if type(retry_after) is not int or retry_after < 0:
        retry_after = None
    messages = {
        404: "Ask Sage deployment not found.",
        429: "Ask Sage rate limit exceeded.",
        500: "Ask Sage reported an internal error.",
        503: "Ask Sage service unavailable.",
    }
    # Older loaders ignore this sidecar export. Import the result type only
    # when a gateway that understands structured inference errors calls it.
    from llm_rosetta.contracts.shim import InferenceError

    return InferenceError(status, messages.get(status, "Ask Sage inference failed."), retry_after)
