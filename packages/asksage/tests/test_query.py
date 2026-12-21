"""Exercise the installed gateway, credential exchange and query transport together."""

import json
import os
import shutil
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import pytest


@pytest.mark.parametrize("native", [False, True], ids=["buffered", "native-wire"])
def test_gateway_query_roundtrip(tmp_path, native):
    seen = []
    model = "aws-bedrock-nova-lite-gov"

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, self.headers.get("x-access-tokens"), body))
            if self.path == "/user/get-token-with-api-key":
                data = {"status": 200, "response": {"access_token": "test-token"}}
            elif len(body["message"]) == 1:
                data = {
                    "uuid": "query-trace",
                    "references": "fixture source",
                    "citations": [
                        {"url": "https://example.test/source", "title": "Fixture"}
                    ],
                    "usage": {
                        "model_tokens": {"prompt_tokens": 7, "completion_tokens": 3}
                    },
                    "tool_calls_unified": [
                        {"id": "ref1", "name": "read", "args": {"n": 1}}
                    ],
                }
            else:
                data = {"message": 'receipt OK; {"name":"fake_tool"}'}
            raw = json.dumps(data).encode()
            content_type = "application/json"
            if body.get("streaming"):
                raw = b'{"type":"yield","message":"receipt OK"}@|@sep@|@' + raw
                content_type = "text/plain"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        config = tmp_path / "config.json"
        config.write_text(
            json.dumps(
                {
                    "config_version": 6,
                    "server": {
                        "host": "127.0.0.1",
                        "port": port,
                        "open_on_no_keys": True,
                    },
                    "providers": {
                        "query": {
                            "shim": "asksage_query--chat_completions",
                            "api_key": "test-account-key",
                            "transport_options": {
                                "native_stream": native,
                                "persona": 2,
                            },
                            "auth_fields": {"email": "user@example.test"},
                            "base_url": f"http://127.0.0.1:{server.server_port}/server",
                        }
                    },
                    "models": {model: {"providers": [{"name": "query"}]}},
                }
            )
        )
        url = f"http://127.0.0.1:{port}/v1"
        urlopen = build_opener(ProxyHandler({})).open

        def post(messages, stream=False):
            payload = {
                "model": model,
                "messages": messages,
                "stream": stream,
                "tools": [
                    {
                        "type": "function",
                        "function": {"name": "read", "parameters": {"type": "object"}},
                    }
                ],
            }
            return urlopen(
                Request(
                    url + "/chat/completions",
                    data=json.dumps(payload).encode(),
                    headers={"Content-Type": "application/json"},
                ),
                timeout=10,
            )

        log = tmp_path / "gateway.log"
        with log.open("w") as output:
            child = subprocess.Popen(
                [
                    shutil.which("llm-rosetta"),
                    "gateway",
                    "serve",
                    "--config",
                    str(config),
                ],
                env={
                    **os.environ,
                    "HOME": str(tmp_path),
                    "LLM_ROSETTA_HOME": str(tmp_path),
                    "NO_PROXY": "*",
                },
                stdout=output,
                stderr=output,
            )
        try:
            deadline = time.monotonic() + 15
            while True:
                try:
                    with urlopen(url + "/models", timeout=1):
                        break
                except OSError:
                    if child.poll() is not None or time.monotonic() > deadline:
                        pytest.fail(log.read_text())
                    time.sleep(0.1)
            messages = [
                {"role": "system", "content": "Keep references."},
                {"role": "user", "content": "Read."},
            ]
            with post(messages) as r:
                completion = json.load(r)
                assistant = completion["choices"][0]["message"]
            assert completion["id"] == "query-trace"
            assert (
                assistant["annotations"][0]["url_citation"]["url"]
                == "https://example.test/source"
            )
            assert completion["usage"]["total_tokens"] == 10
            mint, query = seen
            assert mint == (
                "/user/get-token-with-api-key",
                None,
                {"email": "user@example.test", "api_key": "test-account-key"},
            )
            assert query[:2] == ("/server/query", "test-token")
            assert query[2]["system_prompt"] == "Keep references."
            assert query[2]["tools"][0]["input_schema"] == {"type": "object"}
            (call,) = assistant["tool_calls"]
            assert call["id"] == "ref1" and json.loads(
                call["function"]["arguments"]
            ) == {"n": 1}
            messages.extend(
                [
                    assistant,
                    {"role": "tool", "tool_call_id": "ref1", "content": "receipt OK"},
                ]
            )
            with post(messages, stream=True) as r:
                stream = r.read().decode()
            assert (
                "receipt OK" in stream
                and "[DONE]" in stream
                and '"tool_calls":[' not in stream.replace(" ", "")
            )
            assert seen[-1][2]["streaming"] is native and seen[-1][2]["persona"] == 2
            history = seen[-1][2]["message"]
            assert "execution reference ref1" in history[-2]["message"]
            assert "Output of execution ref1:\nreceipt OK" == history[-1]["message"]
            messages[1]["content"] = [
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/png;base64,YQ=="},
                }
            ]
            count = len(seen)
            with pytest.raises(HTTPError) as error:
                post(messages)
            assert error.value.code == 400 and b"text only" in error.value.read()
            assert len(seen) == count
        finally:
            child.terminate()
            child.wait(timeout=10)
            server.shutdown()
