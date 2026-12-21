"""Replay a gateway Chat tool call through the generated GPT-6 provider."""

import json
import os
import secrets
import socket
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.request import ProxyHandler, Request, build_opener

from llm_rosetta_ext.asksage import migrate


def test_generated_gpt6_tool_receipt(tmp_path):
    model = "gpt-6.2-astra"
    seen = []

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, self.headers.get("Authorization"), body))
            if self.path == "/user/get-token-with-api-key":
                reply = {"response": {"access_token": "fixture-token"}}
            elif self.path == "/server/openai/v1/responses":
                last = body["input"][-1]
                if last.get("type") == "function_call_output" or not body.get("tools"):
                    text = last.get("output", "plain reply")
                    item = {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": text}],
                    }
                else:
                    item = {
                        "type": "function_call",
                        "name": "read",
                        "call_id": "call_1",
                        "arguments": '{"n":1}',
                    }
                reply = {
                    "id": "resp_test",
                    "object": "response",
                    "model": model,
                    "status": "completed",
                    "output": [item],
                }
            else:
                self.send_error(404)
                return
            raw = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        document = migrate.build_document(
            {
                "asksage_server_base_url": f"http://127.0.0.1:{server.server_port}/server",
                "api_key": "fixture-key",
                "email": "test@example.test",
            },
            [model],
        )
        # conftest provides the checkout's extension; don't fetch an index.
        del document["extensions"]
        document["server"].update(host="127.0.0.1", port=port, open_on_no_keys=True)
        config = tmp_path / "gateway.json"
        config.write_text(json.dumps(document))
        env = {
            **os.environ,
            "HOME": str(tmp_path),
            "LLM_ROSETTA_HOME": str(tmp_path),
            "NO_PROXY": "*",
        }
        url = f"http://127.0.0.1:{port}"
        opener = build_opener(ProxyHandler({}))
        messages = [{"role": "user", "content": "Read the receipt."}]

        def post(**fields):
            request = Request(
                url + "/v1/chat/completions",
                headers={"Content-Type": "application/json"},
                data=json.dumps(
                    {"model": model, "messages": messages, **fields}
                ).encode(),
            )
            with opener.open(request, timeout=10) as response:
                return json.load(response)["choices"][0]["message"]

        with subprocess.Popen(
            [
                sys.executable,
                "-m",
                "llm_rosetta",
                "gateway",
                "serve",
                "--config",
                str(config),
            ],
            cwd=tmp_path,
            env=env,
        ) as process:
            try:
                deadline = time.monotonic() + 15
                while True:
                    try:
                        opener.open(url + "/health", timeout=1).close()
                        break
                    except OSError:
                        assert process.poll() is None and time.monotonic() < deadline
                        time.sleep(0.05)
                assert post()["content"] == "plain reply"
                assistant = post(
                    max_tokens=128,
                    tools=[
                        {
                            "type": "function",
                            "function": {
                                "name": "read",
                                "parameters": {"type": "object"},
                            },
                        }
                    ],
                )
                (call,) = assistant["tool_calls"]
                assert call["function"]["name"] == "read"
                assert json.loads(call["function"]["arguments"]) == {"n": 1}
                receipt = secrets.token_hex(12)
                messages.extend(
                    [
                        assistant,
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "content": receipt,
                        },
                    ]
                )
                assert post()["content"] == receipt
            finally:
                process.terminate()
                server.shutdown()

    mint_path = "/user/get-token-with-api-key"
    mints = [request for request in seen if request[0] == mint_path]
    assert mints
    for _, authorization, credentials in mints:
        assert authorization is None
        assert credentials == {"api_key": "fixture-key", "email": "test@example.test"}
    inferences = [request for request in seen if request[0] != mint_path]
    assert len(inferences) == 3
    for path, authorization, body in inferences:
        assert path == "/server/openai/v1/responses"
        assert authorization == "Bearer fixture-token"
        assert body["model"] == model
    assert inferences[1][2]["max_output_tokens"] == 128
    history = inferences[2][2]["input"]
    assert history[-2]["type"] == "function_call"
    assert history[-1]["type"] == "function_call_output"
    assert history[-2]["call_id"] == history[-1]["call_id"] == "call_1"
    assert history[-1]["output"] == receipt
