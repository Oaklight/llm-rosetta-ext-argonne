"""Native /server/query for explicitly mapped models. The service returns one JSON reply."""

import asyncio
import json
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from llm_rosetta.contracts.transport import (
    BufferedChatStream,
    UpstreamResponse,
    UpstreamConnectionError,
)


def _text(content):
    if content is None or isinstance(content, str):
        return content or ""
    if isinstance(content, list) and all(
        isinstance(p, dict)
        and p.get("type") in ("text", "input_text")
        and isinstance(p.get("text"), str)
        for p in content
    ):
        return "\n".join(p["text"] for p in content)
    raise ValueError(
        "Ask Sage native query supports text only; images and other non-text content cannot be sent"
    )


def _query(body):
    model = body["model"]
    history, system = [], []
    for msg in body["messages"]:
        role, text = msg["role"], _text(msg.get("content"))
        if role in ("system", "developer"):
            system.append(text)
            continue
        if role == "tool":
            text = f"Output of execution {msg['tool_call_id']}:\n{text}"
        if role == "assistant":
            for call in msg.get("tool_calls") or []:
                fn = call["function"]
                text += (
                    f"\nPreviously invoked function {fn['name']} with input {fn['arguments']}"
                    f" (execution reference {call['id']})."
                )
        history.append(
            {"user": "gpt" if role == "assistant" else "me", "message": text}
        )
    query = dict(
        model=model,
        message=history,
        streaming=False,
        dataset="none",
        limit_references=0,
        usage=True,
    )
    if system:
        query["system_prompt"] = "\n\n".join(system)
    if body.get("tools"):
        schema = (
            "input_schema" if model.startswith("aws-bedrock-nova-") else "parameters"
        )
        tools = []
        for tool in body["tools"]:
            fn = tool["function"]
            tools.append(
                {
                    "name": fn["name"],
                    "description": fn.get("description", ""),
                    schema: fn.get("parameters", {"type": "object", "properties": {}}),
                }
            )
        query.update(tools=tools, tool_choice=body.get("tool_choice", "auto"))
    for key in (
        "response_format",
        "temperature",
        "max_tokens",
        "max_completion_tokens",
    ):
        if key in body:
            query[key] = body[key]
    return query


def _reply(data, model):
    calls = []
    for call in data.get("tool_calls_unified") or data.get("tool_calls") or []:
        fn = call.get("function") or {
            "name": call["name"],
            "arguments": call.get("args", {}),
        }
        args = fn.get("arguments", {})
        if isinstance(args, str):
            args = json.loads(args)
        if (
            not isinstance(args, dict)
            or not isinstance(fn["name"], str)
            or not fn["name"]
        ):
            raise ValueError("invalid structured function call")
        calls.append(
            {
                "id": call.get("id") or "call_" + uuid.uuid4().hex,
                "type": "function",
                "function": {"name": fn["name"], "arguments": json.dumps(args)},
            }
        )
    text = data.get("message") or ""
    if not isinstance(text, str) or not (calls or text):
        raise ValueError("missing query message or structured calls")
    message = {"role": "assistant", "content": text}
    if calls:
        message["tool_calls"] = calls
    usage = data.get("usage")
    if isinstance(usage, dict):
        usage = usage.get("model_tokens", usage)
    return {
        "id": data.get("uuid") or "chatcmpl-" + uuid.uuid4().hex,
        "model": model,
        "object": "chat.completion",
        "created": int(time.time()),
        "usage": usage,
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": "tool_calls" if calls else "stop",
            }
        ],
    }


def _error(status, message):
    body = {"error": {"message": message}}
    return UpstreamResponse(status, body, json.dumps(body).encode())


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class QueryTransport:
    def __init__(self, timeout=120):
        self.timeout = timeout or 120

    def _post(self, request, timeout, model):
        try:
            with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
                data = json.load(response)
        except HTTPError as exc:
            with exc:
                return UpstreamResponse(
                    exc.code if exc.code >= 400 else 502, None, exc.read()
                )
        except (URLError, OSError) as exc:
            raise UpstreamConnectionError(
                "Ask Sage native query connection failed"
            ) from exc
        except ValueError:
            return _error(502, "Ask Sage native query did not return JSON")
        if not isinstance(data, dict):
            return _error(502, "Invalid Ask Sage native query envelope")
        status, error = data.get("status"), data.get("error")
        if error or isinstance(status, int) and status >= 400:
            code = (
                error.get("http_status", status) if isinstance(error, dict) else status
            )
            return _error(
                code if isinstance(code, int) and 400 <= code < 600 else 502,
                data.get("response")
                or data.get("message")
                or "Ask Sage native query failed",
            )
        try:
            reply = _reply(data, model)
        except (KeyError, TypeError, ValueError, AttributeError):
            return _error(502, "Invalid Ask Sage native query reply or tool arguments")
        return UpstreamResponse(200, reply, json.dumps(reply).encode())

    async def send(self, provider_info, url, body, *, extra_headers=None):
        # Never relay client credentials or follow a redirect with the minted token.
        endpoint = provider_info.base_url.rstrip("/") + "/query"
        try:
            payload = _query(body)
        except (KeyError, ValueError, TypeError) as exc:
            return _error(400, str(exc))
        headers = {"Content-Type": "application/json", **provider_info.auth_headers()}
        req = Request(endpoint, data=json.dumps(payload).encode(), headers=headers)
        return await asyncio.to_thread(
            self._post, req, provider_info.timeout or self.timeout, body["model"]
        )

    async def send_streaming(self, provider_info, url, body, *, extra_headers=None):
        return BufferedChatStream(
            await self.send(provider_info, url, body, extra_headers=extra_headers)
        )

    async def close(self):
        pass


TRANSPORTS = {"asksage_query": QueryTransport}
