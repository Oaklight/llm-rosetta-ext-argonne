"""Translate Chat Completions to and from native Ask Sage query JSON."""

import json
import time
import uuid
from collections.abc import Mapping


def _name(value):
    return isinstance(value, str) and bool(value.strip())


def options(raw):
    """Only the configured provider may enable retrieval or live search."""
    if not isinstance(raw, Mapping):
        raise TypeError("transport_options must be an object")
    opts = {"dataset": "none", "limit_references": 0, "live": 0, **raw}
    unknown = opts.keys() - {
        "persona",
        "dataset",
        "limit_references",
        "live",
        "native_stream",
    }
    if unknown:
        raise ValueError("unknown query option: " + ", ".join(sorted(unknown)))
    dataset = opts["dataset"]
    if not (
        _name(dataset)
        or isinstance(dataset, list)
        and dataset
        and all(map(_name, dataset))
    ):
        raise ValueError("dataset must name one or more datasets")
    for key, allowed in (("live", (0, 1, 2)), ("limit_references", (0, 1))):
        if type(opts[key]) is not int or opts[key] not in allowed:
            raise ValueError(f"{key} must be one of {allowed}")
    if "persona" in opts:
        persona = opts["persona"]
        # Current Server API IDs, or a legacy deployment's named persona.
        if not (_name(persona) or type(persona) is int and persona > 0):
            raise ValueError("persona must be a name or positive integer ID")
    native = opts.pop("native_stream", False)
    if type(native) is not bool:
        raise ValueError("native_stream must be a boolean")
    return opts, native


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


def query(body, opts, streaming=False):
    model = body["model"]
    if (
        not _name(model)
        or not isinstance(body.get("messages"), list)
        or not body["messages"]
    ):
        raise ValueError("query requires a model and messages")
    if body.get("audio") or set(body.get("modalities") or []) - {"text"}:
        raise ValueError("Ask Sage native query supports text only")
    history, system = [], []
    for msg in body["messages"]:
        role, text = msg["role"], _text(msg.get("content"))
        if msg.get("audio") or msg.get("function_call"):
            raise ValueError("unsupported query message content")
        if role in ("system", "developer"):
            system.append(text)
            continue
        if role == "tool":
            text = f"Output of execution {msg['tool_call_id']}:\n{text}"
        elif role == "assistant":
            for call in msg.get("tool_calls") or []:
                fn = call["function"]
                text += (
                    f"\nPreviously invoked function {fn['name']} with input {fn['arguments']}"
                    f" (execution reference {call['id']})."
                )
        elif role != "user":
            raise ValueError("unsupported query message role")
        history.append(
            {"user": "gpt" if role == "assistant" else "me", "message": text}
        )
    result = dict(
        opts, model=model, message=history or "", streaming=streaming, usage=True
    )
    if system:
        result["system_prompt"] = "\n\n".join(system)
    tools = []
    schema = "input_schema" if model.startswith("aws-bedrock-nova-") else "parameters"
    for tool in body.get("tools") or []:
        if tool.get("type") != "function":
            raise ValueError("native query supports only function tools")
        fn = tool["function"]
        params = fn.get("parameters", {"type": "object", "properties": {}})
        if not _name(fn.get("name")) or not isinstance(params, dict):
            raise ValueError("invalid function schema")
        tools.append(
            {
                "name": fn["name"],
                "description": fn.get("description", ""),
                schema: params,
            }
        )
    if tools:
        result["tools"] = tools
    if tools or "tool_choice" in body:
        choice = body.get("tool_choice", "auto")
        if choice not in ("auto", "required", "none") and not (
            isinstance(choice, dict)
            and choice.get("type") == "function"
            and choice["function"]["name"] in [t["name"] for t in tools]
        ):
            raise ValueError("invalid function tool_choice")
        result["tool_choice"] = choice
    for key in (
        "temperature",
        "response_format",
        "max_tokens",
        "max_completion_tokens",
        "reasoning_effort",
    ):
        if key in body:
            result[key] = body[key]
    return result


def service_error(data):
    status, err = data.get("status", 200), data.get("error")
    if isinstance(status, str) and status.isdecimal():
        status = int(status)
    if not err and type(status) is int and 200 <= status < 300:
        nested = data.get("response")
        if isinstance(nested, dict):
            return service_error(nested)
        return None
    detail = err if isinstance(err, dict) else {}
    code = detail.get("http_status", status)
    if isinstance(code, str) and code.isdecimal():
        code = int(code)
    message = next(
        (
            m
            for m in (
                detail.get("message"),
                err,
                data.get("response"),
                data.get("message"),
            )
            if _name(m)
        ),
        "Ask Sage query failed",
    )
    return code if type(code) is int and 400 <= code < 600 else 502, message


def _call(call):
    fn = call.get("function", call)
    args = fn.get("arguments", fn.get("args", {}))
    parsed = json.loads(args) if isinstance(args, str) else args
    if not _name(fn.get("name")) or not isinstance(parsed, dict):
        raise ValueError("invalid structured function call")
    result = {
        "id": call.get("id") or "call_" + uuid.uuid4().hex,
        "type": "function",
        "function": {
            "name": fn["name"],
            "arguments": args if isinstance(args, str) else json.dumps(args),
        },
    }
    if call.get("extra_content"):
        result["extra_content"] = call["extra_content"]
    elif call.get("thought_signature"):
        result["extra_content"] = {
            "google": {"thought_signature": call["thought_signature"]}
        }
    return result


def reply(data, model):
    # Older deployments wrap message/response in a second response object.
    nested = data.get("response")
    fields = {**data, **nested} if isinstance(nested, dict) else data
    calls = [
        _call(c)
        for c in fields.get("tool_calls_unified") or fields.get("tool_calls") or []
    ]
    text = data.get("message") or fields.get("message") or ""
    fallback = fields.get("response")
    if not text and isinstance(fallback, str) and fallback != "OK":
        text = fallback
    if not isinstance(text, str) or not (calls or text) or fields.get("added_obj"):
        raise ValueError("missing text or structured calls, or non-text query result")
    message = {"role": "assistant", "content": text}
    annotations = []
    for citation in fields.get("citations") or []:
        if isinstance(citation, dict) and _name(citation.get("url")):
            source = {
                k: citation[k]
                for k in ("url", "title", "start_index", "end_index")
                if k in citation
            }
            annotations.append({"type": "url_citation", "url_citation": source})
    if annotations:
        message["annotations"] = annotations
    if calls:
        message["tool_calls"] = calls
    result = {
        "object": "chat.completion",
        "created": int(time.time()),
        "id": fields.get("uuid") or "chatcmpl-" + uuid.uuid4().hex,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": "tool_calls" if calls else "stop",
            }
        ],
    }
    metadata = {
        k: fields[k]
        for k in (
            "uuid",
            "references",
            "citations",
            "sources",
            "provenance",
            "status",
            "usage",
        )
        if fields.get(k) is not None
    }
    if metadata:
        result["asksage"] = metadata
    usage = fields.get("usage")
    if isinstance(usage, dict):
        counts = usage.get("model_tokens", usage)
        if isinstance(counts, dict):
            normalized = {
                k: counts[k]
                for k in (
                    "prompt_tokens",
                    "completion_tokens",
                    "total_tokens",
                    "prompt_tokens_details",
                    "completion_tokens_details",
                )
                if k in counts
            }
            for src, dst in [
                ("input_tokens", "prompt_tokens"),
                ("output_tokens", "completion_tokens"),
            ]:
                if src in counts:
                    normalized.setdefault(dst, counts[src])
            if all(
                type(normalized.get(k)) is int
                for k in ("prompt_tokens", "completion_tokens")
            ):
                normalized.setdefault(
                    "total_tokens",
                    normalized["prompt_tokens"] + normalized["completion_tokens"],
                )
            if normalized:
                result["usage"] = normalized
    return result
