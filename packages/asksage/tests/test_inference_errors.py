"""Wire regressions for inference failures, using a local mint and upstream."""

import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from llm_rosetta.contracts import shim

# Older cores can still load the extension, but cannot invoke the detector.
pytestmark = pytest.mark.skipif(
    not hasattr(shim, "InferenceError"),
    reason="requires structured inference error hook",
)


@pytest.fixture
def gateway(tmp_path):
    replies = []

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            if self.path.endswith("/get-token-with-api-key"):
                content_type, data = (
                    "application/json",
                    b'{"response":{"access_token":"fixture"}}',
                )
            else:
                content_type, data = replies.pop(0)
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Retry-After", "17")
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        config = tmp_path / "config.json"
        lanes = ["chat_completions", "messages", "open_responses", "google_generate"]
        config.write_text(
            json.dumps(
                {
                    "config_version": 6,
                    "providers": {
                        lane: {
                            "type": f"asksage--{lane}",
                            "api_key": "fixture",
                            "base_url": f"http://127.0.0.1:{server.server_port}",
                        }
                        for lane in lanes
                    },
                    "models": {lane: lane for lane in lanes},
                    "server": {"open_on_no_keys": True},
                }
            )
        )
        env = {k: os.environ[k] for k in ("PATH", "PYTHONPATH") if k in os.environ}
        env.update(
            HOME=str(tmp_path),
            LLM_ROSETTA_HOME=str(tmp_path),
            NO_PROXY="*",
            ASKSAGE_TOKEN_EMAIL="fixture@example.invalid",
        )
        url = f"http://127.0.0.1:{port}"
        with subprocess.Popen(
            [
                sys.executable,
                "-m",
                "llm_rosetta",
                "gateway",
                "serve",
                "--config",
                str(config),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--data-dir",
                str(tmp_path),
            ],
            env=env,
            cwd=tmp_path,
        ) as child:
            try:
                deadline = time.monotonic() + 15
                while True:
                    try:
                        urlopen(url + "/health", timeout=1).close()
                        break
                    except OSError:
                        assert child.poll() is None and time.monotonic() < deadline
                        time.sleep(0.05)

                def post(reply, *, lane="chat_completions", stream=False, sse=False):
                    if sse:
                        raw = "".join(
                            f"data: {json.dumps(frame)}\n\n" for frame in reply
                        ).encode()
                        replies.append(("text/event-stream", raw))
                    else:
                        replies.append(("application/json", json.dumps(reply).encode()))
                    req = Request(
                        url + "/v1/chat/completions",
                        json.dumps(
                            {
                                "model": lane,
                                "messages": [{"role": "user", "content": "hello"}],
                                "stream": stream,
                            }
                        ).encode(),
                        {"Content-Type": "application/json"},
                    )
                    try:
                        response = urlopen(req, timeout=5)
                    except HTTPError as exc:
                        response = exc
                    with response:
                        return (
                            response.status,
                            response.headers,
                            response.read().decode(),
                        )

                yield post
            finally:
                child.terminate()
                server.shutdown()


def test_json_errors_precede_conversion(gateway):
    for lane, body, expected in [
        (
            "messages",
            {"error": {"http_status": 404, "message": "private deployment"}},
            404,
        ),
        ("open_responses", {"status": 500, "response": "private traceback"}, 500),
        (
            "google_generate",
            {"error": {"http_status": 700, "message": "private text"}},
            502,
        ),
        (
            "chat_completions",
            {"status": 429, "response": "private prompt", "retry_after": 23},
            429,
        ),
    ]:
        status, headers, raw = gateway(body, lane=lane)
        assert status == expected
        assert (
            "private" not in raw
            and "error" in json.loads(raw)
            and "choices" not in json.loads(raw)
        )
        assert headers["Retry-After"] == ("23" if expected == 429 else "17")


def test_stream_refusals(gateway):
    failure = {"status": 429, "message": "private prompt"}
    # Both a JSON refusal instead of SSE and an error in the first SSE frame
    # are still early enough to send a JSON response with the real status.
    for lane, reply, sse in [
        ("chat_completions", failure, False),
        ("messages", [failure], True),
    ]:
        status, headers, raw = gateway(reply, lane=lane, stream=True, sse=sse)
        assert status == 429 and headers["Retry-After"] == "17"
        assert (
            "private" not in raw
            and json.loads(raw)["error"]["type"] == "rate_limit_error"
        )


def test_late_error_terminates_without_success(gateway):
    delta = {
        "model": "m",
        "id": "turn",
        "choices": [{"index": 0, "delta": {"content": "first"}}],
    }
    error = {"error": {"http_status": 429, "message": "private detail"}}
    status, _, raw = gateway([delta, error, delta], stream=True, sse=True)
    assert status == 200
    events = [
        json.loads(line[6:]) for line in raw.splitlines() if line.startswith("data: {")
    ]
    assert events[-1]["error"]["type"] == "rate_limit_error"
    assert "private" not in raw and raw.count("first") == 1
    assert not any(
        choice.get("finish_reason")
        for event in events
        for choice in event.get("choices", [])
    )


def test_chat_text_is_not_an_error(gateway):
    text = 'An error example: {"status":429,"response":"slow down"}'
    body = {
        "id": "turn",
        "model": "m",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": text},
            }
        ],
    }
    status, _, raw = gateway(body)
    assert status == 200 and json.loads(raw)["choices"][0]["message"]["content"] == text
