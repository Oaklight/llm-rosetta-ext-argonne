"""Replay the gateway's own Chat response against both Argonne Gemini lanes."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.request import Request, urlopen

import pytest

SIGNATURE = "+/opaque=="
EXTRA = {"google": {"thought_signature": SIGNATURE}}


@pytest.fixture
def gateway(tmp_path):
    received = []

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path.endswith("/get-token-with-api-key"):
                self.reply({"response": {"access_token": "fixture"}})
                return
            google = "contents" in body
            stream = body.get("stream") or ":streamGenerateContent" in self.path
            calls, results = {}, {}
            if google:
                for turn in body["contents"]:
                    for part in turn["parts"]:
                        if call := part.get("functionCall"):
                            calls[call["id"]] = part.get("thoughtSignature")
                        if result := part.get("functionResponse"):
                            results[result["id"]] = result["response"]["output"]
            else:
                for message in body["messages"]:
                    for call in message.get("tool_calls", []):
                        calls[call["id"]] = (
                            call.get("extra_content", {}).get("google", {}).get("thought_signature")
                        )
                    if message["role"] == "tool":
                        results[message["tool_call_id"]] = message["content"]
            received.append((calls, results))
            done = bool(calls or results)
            expected = None if body.get("model") == "gemini-other" else SIGNATURE
            if done and (
                calls != {"a": expected, "b": None}
                or set(results) != {"a", "b"}
                or any(f"receipt-{key}" not in results[key] for key in results)
            ):
                self.send_error(400, "wrong signature or mismatched receipts")
                return

            def args(key):
                return {"path": str(tmp_path / key)}

            if google:
                parts = (
                    [{"text": "verified"}]
                    if done
                    else [
                        {"functionCall": {"name": "read", "id": key, "args": args(key)}}
                        for key in "ab"
                    ]
                )
                if not done:
                    parts[0]["thoughtSignature"] = SIGNATURE
                chunks = [[p] for p in parts] if stream else [parts]
                frames = [
                    {"candidates": [{"index": 0, "content": {"role": "model", "parts": chunk}}]}
                    for chunk in chunks
                ]
                if stream:
                    frames.append({"candidates": [{"index": 0}]})
                frames[-1]["candidates"][0]["finishReason"] = "STOP"
                for frame in frames:
                    frame.update(responseId="turn", modelVersion="gemini-asksage")
            else:
                entries = [
                    {
                        "id": key,
                        "type": "function",
                        "function": {"name": "read", "arguments": json.dumps(args(key))},
                    }
                    for key in "ab"
                ]
                entries[0]["extra_content"] = EXTRA
                messages = [
                    {
                        "role": "assistant",
                        **({"content": "verified"} if done else {"tool_calls": entries}),
                    }
                ]
                if stream and not done:
                    fragments = []
                    for index, entry in enumerate(entries):
                        text = entry["function"]["arguments"]
                        entry.update(index=index, function={"name": "read", "arguments": text[:1]})
                        fragments.append({"index": index, "function": {"arguments": text[1:]}})
                    messages.append({"tool_calls": fragments[::-1]})
                frames = [
                    {
                        "id": "turn",
                        "model": body["model"],
                        "created": 1,
                        "choices": [
                            {
                                "index": 0,
                                "delta" if stream else "message": message,
                                "finish_reason": None,
                            }
                        ],
                    }
                    for message in messages
                ]
                frames[-1]["choices"][0]["finish_reason"] = "stop" if done else "tool_calls"
            self.reply(frames if stream else frames[0], stream)

        def reply(self, value, stream=False):
            data = (
                "".join(f"data: {json.dumps(frame)}\n\n" for frame in value) + "data: [DONE]\n\n"
                if stream
                else json.dumps(value)
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as upstream:
        Thread(target=upstream.serve_forever, daemon=True).start()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{upstream.server_port}"
        providers = {
            name: {"type": lane, "base_url": base, "api_key": "fixture"}
            for name, lane in [
                ("argo", "argo--chat_completions"),
                ("asksage", "asksage--google_generate"),
            ]
        }
        config = tmp_path / "gateway.json"
        config.write_text(
            json.dumps(
                {
                    "config_version": 6,
                    "providers": providers,
                    "models": {
                        "gemini-other": "argo",
                        **{f"gemini-{name}": name for name in providers},
                    },
                    "server": {"open_on_no_keys": True},
                }
            )
        )
        namespace = tmp_path / "llm_rosetta_ext"
        namespace.mkdir()
        for name in providers:
            (namespace / name).symlink_to(Path(__file__).resolve().parents[1] / "packages" / name)
        env = {
            **os.environ,
            "HOME": str(tmp_path),
            "ASKSAGE_TOKEN_EMAIL": "fixture@example.com",
            "PYTHONPATH": os.pathsep.join((str(tmp_path), os.environ.get("PYTHONPATH", ""))),
        }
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
        ) as process:
            try:
                deadline = time.monotonic() + 15
                while True:
                    try:
                        urlopen(url + "/health", timeout=1).close()
                        break
                    except OSError:
                        assert process.poll() is None and time.monotonic() < deadline
                        time.sleep(0.05)
                yield url, received
            finally:
                process.terminate()
                upstream.shutdown()


@pytest.mark.parametrize("lane", ["argo", "asksage"])
@pytest.mark.parametrize("stream", [False, True])
def test_replay(gateway, lane, stream):
    url, _ = gateway
    messages = [{"role": "user", "content": "Read the receipts"}]

    def post(stream, model=f"gemini-{lane}"):
        data = json.dumps({"model": model, "messages": messages, "stream": stream}).encode()
        with urlopen(
            Request(url + "/v1/chat/completions", data, {"Content-Type": "application/json"}),
            timeout=10,
        ) as response:
            return response.read().decode()

    raw = post(stream)
    if stream:
        by_index = {}
        for line in raw.splitlines():
            if not line.startswith("data: {"):
                continue
            for choice in json.loads(line.removeprefix("data: "))["choices"]:
                for fragment in choice["delta"].get("tool_calls", []):
                    call = by_index.setdefault(fragment["index"], {"function": {"arguments": ""}})
                    call.update(
                        {k: v for k, v in fragment.items() if k not in ("index", "function")}
                    )
                    function = fragment.get("function", {})
                    if "name" in function:
                        call["function"]["name"] = function["name"]
                    call["function"]["arguments"] += function.get("arguments", "")
        message = {"role": "assistant", "tool_calls": list(by_index.values())}
    else:
        message = json.loads(raw)["choices"][0]["message"]
    calls = message["tool_calls"]
    assert [(c["id"], c.get("extra_content")) for c in calls] == [("a", EXTRA), ("b", None)]
    messages.append(message)
    for call in reversed(calls):
        key = call["id"]
        assert Path(json.loads(call["function"]["arguments"])["path"]).name == key
        messages.append({"role": "tool", "tool_call_id": key, "content": f"receipt-{key}"})
    assert json.loads(post(False))["choices"][0]["message"]["content"] == "verified"
    assert json.loads(post(False, "gemini-other"))["choices"][0]["message"]["content"] == "verified"


@pytest.mark.skipif(not shutil.which("opencode"), reason="requires the OpenCode V2 client")
@pytest.mark.parametrize("lane", ["argo", "asksage"])
def test_opencode_replay(gateway, tmp_path, lane):
    url, received = gateway
    for key in "ab":
        (tmp_path / key).write_text(f"receipt-{key}")
    model = f"gemini-{lane}"
    config = {
        "providers": {
            "fixture": {
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": url + "/v1", "apiKey": "fixture"},
                "models": {model: {}},
            }
        }
    }
    (tmp_path / "opencode.json").write_text(json.dumps(config))
    env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"], "OPENCODE_DISABLE_MODELS_FETCH": "1"}
    run = subprocess.run(
        [
            "opencode",
            "--standalone",
            "run",
            "--model",
            "fixture/" + model,
            "Read the two receipt files",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        check=False,
        text=True,
        timeout=60,
    )
    assert run.returncode == 0 and "verified" in run.stdout, run.stderr + run.stdout
    assert any(results for _, results in received)
