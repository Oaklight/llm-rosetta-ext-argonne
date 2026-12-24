"""The installed Messages shim, with a real gateway and loopback AskSage host."""

import asyncio
import http.client
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from llm_rosetta_gateway.app import create_app
from llm_rosetta_gateway.config import GatewayConfig
from llm_rosetta_gateway.transport.token_refresh import seed_credential


TOOL = {
    "type": "tool_use",
    "id": "call_weather",
    "name": "weather",
    "input": {"city": "Paris"},
}
USAGE = {"input_tokens": 6, "output_tokens": 3, "cache_read_input_tokens": 4}


def tool_stream(chat, model):
    if chat:
        deltas = [
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "index": 0,
                        "id": TOOL["id"],
                        "type": "function",
                        "function": {"name": "weather", "arguments": '{"city":'},
                    }
                ],
            },
            {"tool_calls": [{"index": 0, "function": {"arguments": '"Paris"}'}}]},
            {},
        ]
        for index, delta in enumerate(deltas):
            yield {
                "id": "chatcmpl-1",
                "object": "chat.completion.chunk",
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "delta": delta,
                        "finish_reason": "tool_calls" if index == 2 else None,
                    }
                ],
            }
        yield {
            "id": "chatcmpl-1",
            "model": model,
            "choices": [],
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 3,
                "prompt_tokens_details": {"cached_tokens": 4},
            },
        }
    else:
        yield {
            "type": "message_start",
            "message": {
                "id": "msg_1",
                "type": "message",
                "model": model,
                "role": "assistant",
                "content": [],
                "stop_reason": None,
                "usage": dict(USAGE, output_tokens=0),
            },
        }
        yield {
            "type": "content_block_start",
            "index": 0,
            "content_block": dict(TOOL, input={}),
        }
        yield {
            "type": "content_block_delta",
            "index": 0,
            "delta": {
                "type": "input_json_delta",
                "partial_json": json.dumps(TOOL["input"]),
            },
        }
        yield {"type": "content_block_stop", "index": 0}
        yield {
            "type": "message_delta",
            "delta": {"stop_reason": "tool_use"},
            "usage": {"output_tokens": 3},
        }
        yield {"type": "message_stop"}


@pytest.fixture
def upstream():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, body, self.headers.get("x-api-key")))
            content_type = "application/json"
            if self.path == "/user/get-token-with-api-key":
                payload = {"response": {"access_token": "fixture-token"}, "status": 200}
            elif self.path.endswith("/count_tokens"):
                payload = {"input_tokens": 123}
            elif body.get("stream"):
                chat = body["model"].startswith("google-")
                content_type = "text/event-stream"
                frames = []
                for event in tool_stream(chat, body["model"]):
                    prefix = "" if chat else f"event: {event['type']}\n"
                    frames.append(f"{prefix}data: {json.dumps(event)}\n\n")
                if chat:
                    frames.append("data: [DONE]\n\n")
                payload = "".join(frames)
            elif body["model"].startswith("google-"):
                payload = {
                    "id": "chatcmpl-2",
                    "model": body["model"],
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Sunny"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 10,
                        "completion_tokens": 3,
                        "prompt_tokens_details": {"cached_tokens": 4},
                    },
                }
            else:
                payload = {
                    "id": "msg_2",
                    "type": "message",
                    "model": body["model"],
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Sunny"}],
                    "stop_reason": "end_turn",
                    "usage": USAGE,
                }
            raw = (
                payload if isinstance(payload, str) else json.dumps(payload)
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def post(port, path, body):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        client.request(
            "POST", path, json.dumps(body), {"Content-Type": "application/json"}
        )
        response = client.getresponse()
        raw = response.read()
        assert response.status == 200, raw
        if body.get("stream"):
            return [
                json.loads(line[5:])
                for line in raw.splitlines()
                if line.startswith(b"data:")
            ]
        assert response.getheader("x-rosetta-token-count") != "estimate"
        return json.loads(raw)
    finally:
        client.close()


@pytest.mark.parametrize(
    "model,path",
    [
        ("google-claude-fixture", "/messages"),
        ("aws-bedrock-claude-fixture", "/v1/messages"),
    ],
)
def test_messages_lane_tool_round_trip(register, upstream, tmp_path, model, path):
    register("asksage")
    url, requests = upstream
    config = GatewayConfig(
        {
            "providers": {
                "fixture": {
                    "type": "asksage--messages",
                    "api_key": "fixture-key",
                    "auth_fields": {"email": "test@example.invalid"},
                    "base_url": url + "/server/anthropic",
                }
            },
            "models": {"alias": {"provider": "fixture", "upstream_model": model}},
            "server": {"open_on_no_keys": True, "data_dir": str(tmp_path)},
        }
    )
    image = {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": "aGk="},
    }
    request = {
        "model": "alias",
        "system": "Check the weather.",
        "tools": [{"name": "weather", "input_schema": {"type": "object"}}],
        "messages": [
            {"role": "user", "content": [image, {"type": "text", "text": "Paris?"}]}
        ],
    }

    async def run():
        await seed_credential(config.providers["fixture"])
        app = await create_app(config)
        async with await asyncio.start_server(
            app._handle_connection, "127.0.0.1", 0
        ) as listener:
            port = listener.sockets[0].getsockname()[1]
            assert await asyncio.to_thread(
                post, port, path + "/count_tokens", request
            ) == {"input_tokens": 123}
            events = await asyncio.to_thread(
                post,
                port,
                path,
                dict(
                    request,
                    stream=True,
                    max_tokens=128,
                    tool_choice={"type": "tool", "name": "weather"},
                ),
            )
            assert [e["type"] for e in events].count("message_stop") == 1
            (call,) = [
                e["content_block"]
                for e in events
                if e["type"] == "content_block_start"
                and e["content_block"]["type"] == "tool_use"
            ]
            args = "".join(
                e["delta"]["partial_json"]
                for e in events
                if e["type"] == "content_block_delta"
                and e["delta"]["type"] == "input_json_delta"
            )
            call = dict(call, input=json.loads(args))
            assert call == TOOL
            result = {
                "type": "tool_result",
                "tool_use_id": call["id"],
                "content": "Sunny",
            }
            replay = [
                *request["messages"],
                {"role": "assistant", "content": [call]},
                {"role": "user", "content": [result]},
            ]
            answer = await asyncio.to_thread(
                post, port, path, dict(request, max_tokens=128, messages=replay)
            )
            assert answer["content"][0]["text"] == "Sunny"
            assert answer["stop_reason"] == "end_turn"
            assert answer["usage"]["cache_read_input_tokens"] == 4

    asyncio.run(run())
    token, count, first, second = requests
    assert token[:2] == (
        "/user/get-token-with-api-key",
        {"api_key": "fixture-key", "email": "test@example.invalid"},
    )
    assert count == (
        "/server/anthropic/v1/messages/count_tokens",
        dict(request, model=model),
        "fixture-token",
    )
    assert first[0] == second[0] == "/server/anthropic/v1/messages"
    assert first[2] == second[2] == "fixture-token"
    assert first[1]["tool_choice"]["name"] == "weather"
    assert first[1]["messages"][0]["content"][0] == image
    assert "Check the weather." in str(first[1]["system"])
    assert second[1]["messages"][-1]["content"][0]["tool_use_id"] == TOOL["id"]
