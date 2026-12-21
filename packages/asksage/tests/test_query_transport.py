"""Exercise the 0.14.1 public transport surface against a loopback vendor."""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from llm_rosetta.contracts.transport import (
    UpstreamConnectionError,
    UpstreamTimeoutError,
)
from llm_rosetta_ext.asksage.transport import QueryTransport
from llm_rosetta_ext.asksage.transport.query import options, query, reply

BODY = {"model": "m", "messages": [{"role": "user", "content": "hello"}]}
TOOL = {
    "type": "function",
    "function": {"name": "read", "parameters": {"type": "object"}},
}


@pytest.mark.parametrize(
    "data,text",
    [
        ({"message": "real", "response": "OK"}, "real"),
        ({"response": {"message": "nested", "response": "OK"}}, "nested"),
        ({"response": {"response": "wrapped"}}, "wrapped"),
        ({"response": "direct"}, "direct"),
    ],
)
def test_legacy_text_envelopes(data, text):
    assert reply(data, "m")["choices"][0]["message"] == {
        "role": "assistant",
        "content": text,
    }


@pytest.mark.parametrize(
    "choice",
    ["none", "required", "auto", {"type": "function", "function": {"name": "read"}}],
)
def test_query_provider_options_and_tool_choice(choice):
    opts, native = options(
        {"persona": 2, "dataset": ["a", "b"], "limit_references": 1, "live": 2}
    )
    payload = query(
        {
            **BODY,
            "messages": [
                {"role": "developer", "content": "instruction"},
                *BODY["messages"],
            ],
            "tools": [TOOL],
            "tool_choice": choice,
            "live": 0,
            "reasoning_effort": "low",
        },
        opts,
    )
    assert not native and not payload["streaming"]
    assert payload["tools"] == [
        {"name": "read", "description": "", "parameters": {"type": "object"}}
    ]
    assert (
        payload["tool_choice"] == choice and payload["system_prompt"] == "instruction"
    )
    assert payload["message"] == [{"user": "me", "message": "hello"}]
    assert payload["reasoning_effort"] == "low" and all(
        payload[k] == v for k, v in opts.items()
    )


@pytest.mark.parametrize(
    "invalid",
    [
        {"dataset": []},
        {"dataset": [1]},
        {"live": True},
        {"live": 3},
        {"limit_references": -1},
        {"persona": 0},
        {"native_stream": "yes"},
        {"streaming": True},
    ],
)
def test_invalid_options(invalid):
    with pytest.raises(ValueError):
        options(invalid)


@pytest.fixture
def vendor():
    state = SimpleNamespace(payload={}, status=200, seen=[], send=None, headers={})

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state.seen.append((self.path, self.headers, None))
            self.respond()

        def do_POST(self):
            state.seen.append(
                (
                    self.path,
                    self.headers,
                    json.loads(self.rfile.read(int(self.headers["content-length"]))),
                )
            )
            self.respond()

        def respond(self):
            self.send_response(state.status)
            for key, value in state.headers.items():
                self.send_header(key, value)
            self.end_headers()
            try:
                if state.send:
                    state.send(self.wfile)
                else:
                    self.wfile.write(json.dumps(state.payload).encode())
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(
            target=lambda: server.serve_forever(poll_interval=0.02), daemon=True
        )
        thread.start()
        state.provider = SimpleNamespace(
            base_url=f"http://127.0.0.1:{server.server_port}/server",
            transport_options={},
            auth_headers=lambda: {"x-access-tokens": "minted"},
            timeout=3,
        )
        try:
            yield state
        finally:
            server.shutdown()
            thread.join()


def test_catalogue_relative_absolute_and_foreign(vendor):
    lane = QueryTransport()
    vendor.payload = {"data": [{"id": "m", "context_window": 8192}], "object": "list"}
    base = vendor.provider.base_url
    for path in ("/get-models?format=full", base + "/get-models?format=full"):
        result = asyncio.run(lane.list_models(vendor.provider, path))
        assert result.body == vendor.payload
        url, headers, body = vendor.seen[-1]
        assert (
            url == "/server/get-models?format=full"
            and body is None
            and headers["x-access-tokens"] == "minted"
        )
    assert (
        asyncio.run(
            lane.list_models(vendor.provider, "https://other.invalid/models")
        ).status_code
        == 400
    )
    assert len(vendor.seen) == 2


def test_buffered_tool_chunks_and_accounting(vendor):
    vendor.payload = {
        "status": 200,
        "response": {
            "response": "OK",
            "uuid": "trace",
            "references": "citation",
            "tool_calls": [
                {"id": "a", "function": {"name": "read", "arguments": "{}"}},
                {"name": "read", "args": {"n": 2}},
            ],
            "usage": {
                "model_tokens": {"input_tokens": 5, "output_tokens": 2},
                "charge": 9,
            },
        },
    }

    async def run():
        async with await QueryTransport().send_streaming(
            vendor.provider,
            "https://never.invalid",
            BODY,
            extra_headers={"Authorization": "Bearer incoming"},
        ) as stream:
            return [c async for c in stream]

    first, end, usage = asyncio.run(run())
    assert first["id"] == end["id"] == usage["id"] == "trace"
    assert first["object"] == "chat.completion.chunk"
    calls = first["choices"][0]["delta"]["tool_calls"]
    assert (
        [c["index"] for c in calls] == [0, 1]
        and calls[0]["id"] == "a"
        and calls[1]["id"].startswith("call_")
    )
    assert first["choices"][0]["delta"]["content"] == ""
    assert (
        end["choices"][0]["finish_reason"] == "tool_calls"
        and end["asksage"]["references"] == "citation"
    )
    assert end["asksage"]["usage"]["charge"] == 9
    assert usage["choices"] == [] and usage["usage"] == {
        "prompt_tokens": 5,
        "completion_tokens": 2,
        "total_tokens": 7,
    }
    path, headers, payload = vendor.seen[0]
    assert (
        path == "/server/query"
        and not payload["streaming"]
        and headers.get("Authorization") is None
    )


@pytest.mark.parametrize(
    "status,data,expected",
    [
        (401, {"message": "denied"}, 401),
        (200, {"response": "busy", "status": "429"}, 429),
        (200, {"error": {"http_status": 403, "message": "denied"}}, 403),
        (200, {"response": {"status": 500, "response": "bad"}}, 500),
        (200, {"tool_calls": [{"name": "bad", "args": "[]"}]}, 502),
        (200, {"message": "attachment", "added_obj": {"url": "file"}}, 502),
        (200, {}, 502),
        (200, ["not an envelope"], 502),
        (200, {"response": "OK", "status": 200}, 502),
    ],
)
def test_errors_have_status_and_no_success_chunks(vendor, status, data, expected):
    vendor.status, vendor.payload = status, data

    async def run():
        async with await QueryTransport().send_streaming(
            vendor.provider, "", BODY
        ) as s:
            assert s.status_code == expected and s.is_error and await s.read_error()
            assert [c async for c in s] == []

    asyncio.run(run())


def test_redirect_and_timeout(vendor):
    vendor.status = 307
    vendor.headers = {"Location": vendor.provider.base_url + "/other"}
    assert (
        asyncio.run(QueryTransport().send(vendor.provider, "", BODY)).status_code == 502
    )
    assert len(vendor.seen) == 1
    vendor.status, vendor.headers = 200, {}
    release = threading.Event()
    vendor.send = lambda f: release.wait(3)
    vendor.provider.timeout = 0.05
    try:
        with pytest.raises(UpstreamTimeoutError):
            asyncio.run(QueryTransport().send(vendor.provider, "", BODY))
    finally:
        release.set()


def test_native_wire_emits_before_final_envelope(vendor):
    release = threading.Event()
    vendor.provider.transport_options = {"native_stream": True}
    vendor.headers = {"Content-Type": "text/plain"}

    def send(f):
        f.write(b'{"type":"yield","message":"hello","uuid":"id"}@|@s')
        f.write(b"ep@|@")
        f.flush()
        assert release.wait(2), "client buffered the first frame"
        f.write(
            '{"type":"completion","message":"hello 🌐","references":"src"}'.encode()
        )

    vendor.send = send

    async def run():
        async with await QueryTransport().send_streaming(
            vendor.provider, "", BODY
        ) as s:
            it = aiter(s)
            first = await anext(it)
            assert first["choices"][0]["delta"] == {
                "role": "assistant",
                "content": "hello",
            }
            release.set()
            tail, end = [c async for c in it]
            assert (
                tail["choices"][0]["delta"] == {"content": " 🌐"}
                and end["asksage"]["references"] == "src"
            )

    try:
        asyncio.run(run())
    finally:
        release.set()
    assert vendor.seen[0][2]["streaming"] is True


@pytest.mark.parametrize(
    "wire",
    [
        b'{"type":"yield","message":"hi"}',
        b'{"type":"yield","message":"hi"}@|@sep@|@{"status":429,"response":"quota"}',
    ],
)
def test_native_truncation_or_late_error_is_not_stop(vendor, wire):
    vendor.provider.transport_options = {"native_stream": True}
    vendor.headers = {"Content-Type": "text/plain"}
    vendor.send = lambda f: f.write(wire)

    async def run():
        async with await QueryTransport().send_streaming(
            vendor.provider, "", BODY
        ) as s:
            it = aiter(s)
            assert (await anext(it))["choices"][0]["delta"]["content"] == "hi"
            with pytest.raises(UpstreamConnectionError):
                await anext(it)

    asyncio.run(run())
