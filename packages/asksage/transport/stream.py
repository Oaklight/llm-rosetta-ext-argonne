"""Parsed Chat chunks; the host owns SSE framing and the [DONE] terminator."""

import asyncio
import json
import time
import uuid
from http.client import HTTPException

from llm_rosetta.contracts.transport import (
    UpstreamConnectionError,
    UpstreamStream,
    UpstreamTimeoutError,
)

from .query import reply, service_error


def _chunk(header, delta, finish=None):
    return {
        **header,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


def _completion_chunks(body, header, prefix=""):
    choice = body["choices"][0]
    delta = dict(choice["message"])
    if prefix:
        if not delta["content"].startswith(prefix):
            raise UpstreamConnectionError(
                "query final message differs from streamed text"
            )
        delta["content"] = delta["content"][len(prefix) :]
        delta.pop("role")
    if "tool_calls" in delta:
        delta["tool_calls"] = [
            dict(call, index=i) for i, call in enumerate(delta["tool_calls"])
        ]
    if (
        delta.get("content")
        or delta.get("tool_calls")
        or delta.get("annotations")
        or "role" in delta
    ):
        yield _chunk(header, delta)
    end = _chunk(header, {}, choice["finish_reason"])
    if "asksage" in body:
        end["asksage"] = body["asksage"]
    yield end
    if "usage" in body:
        yield {**header, "choices": [], "usage": body["usage"]}


class QueryStream(UpstreamStream):
    """One completed query; also represents failures before stream admission."""

    def __init__(self, response):
        self.response = response
        self.status_code = response.status_code

    async def read_error(self):
        return self.response.error_text

    async def __aiter__(self):
        if not self.is_error:
            body = self.response.body
            header = {k: body[k] for k in ("model", "id", "created")}
            for chunk in _completion_chunks(
                body, dict(header, object="chat.completion.chunk")
            ):
                yield chunk

    async def close(self):
        pass


async def frames(response):
    """Vendor text/plain JSON frames; HTTP read boundaries are arbitrary."""
    sep = b"@|@sep@|@"
    pending = bytearray()
    while True:
        try:
            piece = await asyncio.to_thread(response.read1, 65536)
        except TimeoutError as exc:
            raise UpstreamTimeoutError("Ask Sage stream read timed out") from exc
        except (OSError, HTTPException) as exc:
            raise UpstreamConnectionError("Ask Sage stream read failed") from exc
        pending.extend(piece)
        while True:
            end = pending.find(sep)
            if end < 0 and piece:
                break
            if end < 0:
                end = len(pending)
            raw = pending[:end].strip()
            del pending[: end + len(sep)]
            if raw:
                frame = json.loads(raw)
                if not isinstance(frame, dict):
                    raise ValueError("expected query frame object")
                yield frame
            if not piece and not pending:
                return


class NativeStream(UpstreamStream):
    """Consume yield frames immediately, then reconcile the full final envelope."""

    status_code = 200

    def __init__(self, response, iterator, first, model):
        self.response, self.iterator, self.first = response, iterator, first
        self.header = {
            "object": "chat.completion.chunk",
            "model": model,
            "created": int(time.time()),
            "id": first.get("uuid") or "chatcmpl-" + uuid.uuid4().hex,
        }

    async def read_error(self):
        return ""

    async def __aiter__(self):
        text = []
        frame = self.first
        try:
            while frame.get("type") == "yield":
                value = frame.get("message")
                if not isinstance(value, str):
                    raise TypeError("expected partial query text")
                if value:
                    delta = {"content": value}
                    if not text:
                        delta["role"] = "assistant"
                    text.append(value)
                    yield _chunk(self.header, delta)
                frame = await anext(self.iterator, None)
                if frame is None:
                    raise ValueError("query ended before final frame")
                error = service_error(frame)
                if error:
                    raise UpstreamConnectionError(
                        f"Ask Sage query failed ({error[0]}): {error[1]}"
                    )
            final = reply(frame, self.header["model"])
            for chunk in _completion_chunks(final, self.header, "".join(text)):
                yield chunk
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            raise UpstreamConnectionError("invalid Ask Sage query stream") from exc
        finally:
            await self.close()

    async def close(self):
        self.response.close()
        await self.iterator.aclose()
