"""Native query HTTP client using only stdlib and released transport contracts."""

import asyncio
import json
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from llm_rosetta.contracts.transport import (
    UpstreamConnectionError,
    UpstreamResponse,
    UpstreamTimeoutError,
)

from .query import options, query, reply, service_error
from .stream import NativeStream, QueryStream, frames


def _json(status, body):
    return UpstreamResponse(status, body, json.dumps(body).encode())


def _error(status, message):
    return _json(status, {"error": {"message": message}})


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _request(req, timeout, stream):
    try:
        try:
            response = build_opener(_NoRedirect()).open(req, timeout=timeout)
        except HTTPError as exc:
            with exc:
                return UpstreamResponse(
                    exc.code if exc.code >= 400 else 502, None, exc.read()
                )
        if stream and response.headers.get_content_type() == "text/plain":
            return response  # NativeStream owns this socket.
        with response:
            body = json.load(response)
        if not isinstance(body, dict):
            return _error(502, "Expected an Ask Sage JSON object")
        error = service_error(body)
        return _error(*error) if error else _json(200, body)
    except (URLError, TimeoutError, OSError, HTTPException) as exc:
        if isinstance(getattr(exc, "reason", exc), TimeoutError):
            raise UpstreamTimeoutError("Ask Sage request timed out") from exc
        raise UpstreamConnectionError("Ask Sage connection failed") from exc
    except ValueError:
        return _error(502, "Invalid Ask Sage JSON envelope")


def _origin(url):
    parts = urlsplit(url)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
    ):
        raise ValueError("invalid Ask Sage endpoint")
    return (
        parts.scheme,
        parts.hostname,
        parts.port or (443 if parts.scheme == "https" else 80),
    )


class QueryTransport:
    def __init__(self, timeout=None):
        self.timeout = timeout or 120

    async def _query(self, provider, body, stream):
        try:
            opts, native = options(provider.transport_options)
            _origin(provider.base_url)
        except (TypeError, ValueError) as exc:
            return _error(500, str(exc))
        native = native and stream
        try:
            payload = query(body, opts, native)
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            return _error(400, str(exc))
        # Always bind the token to the deployment that minted it. Incoming
        # Authorization, extra_headers and host-generated format URLs are not query inputs.
        req = Request(
            provider.base_url.rstrip("/") + "/query",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", **provider.auth_headers()},
        )
        response = await asyncio.to_thread(
            _request, req, provider.timeout or self.timeout, native
        )
        if not isinstance(response, UpstreamResponse):
            iterator = frames(response)
            try:
                first = await anext(iterator, None)
                if first is None:
                    raise ValueError("empty query stream")
                error = service_error(first)
                if not error:
                    return NativeStream(response, iterator, first, body["model"])
                result = _error(*error)
            except ValueError:
                result = _error(502, "Invalid Ask Sage query stream")
            except BaseException:
                response.close()
                raise
            response.close()
            await iterator.aclose()
            return result
        if response.is_error:
            return response
        try:
            return _json(200, reply(response.body, body["model"]))
        except (KeyError, ValueError, TypeError, AttributeError):
            return _error(502, "Invalid Ask Sage native query reply or tool arguments")

    async def send(self, provider_info, url, body, *, extra_headers=None):
        return await self._query(provider_info, body, False)

    async def send_streaming(self, provider_info, url, body, *, extra_headers=None):
        response = await self._query(provider_info, body, True)
        return (
            QueryStream(response)
            if isinstance(response, UpstreamResponse)
            else response
        )

    async def list_models(self, provider_info, path, *, timeout=10.0):
        base = provider_info.base_url.rstrip("/")
        try:
            url = path if urlsplit(path).scheme else base + "/" + path.lstrip("/")
            if _origin(url) != _origin(base) or path.startswith("//"):
                raise ValueError("query catalogue must use the credential origin")
        except ValueError as exc:
            return _error(400, str(exc))
        req = Request(url, headers=provider_info.auth_headers())
        return await asyncio.to_thread(_request, req, timeout, False)

    async def close(self):
        pass
