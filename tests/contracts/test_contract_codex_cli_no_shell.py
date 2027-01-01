"""Contract · Codex CLI (codex exec) · no shell

Inline 2027-01-01 · A Codex reading cannot read the helper's keys

Story: A caption holds a prompt injection, and the model obeys it: it asks Codex to run `cat .env`. The real Codex CLI
refuses the tool call, so the key never reaches the model, and the reading still ends with its answer.

Setup: the command in CODEX_BIN, else `codex` on PATH; no login, no network and no model. A local fake of the Responses
API stands in for the model: it asks for the shell once, then answers. CODEX_BIN points at a script that adds this
fake as the model provider to the adapter's own options. The helper home holds a `.env` with an invented key. Skips
when the command does not run.
"""
import json
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from fact_checker.adapters.llm_codex_cli import CodexCLI

KEY = "sk-invented-1"
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}
USAGE = {"input_tokens": 1, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 1,
         "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 2}


def test_contract_codex_cli_no_shell(tmp_path, monkeypatch):
    codex = shutil.which(os.environ.get("CODEX_BIN", "codex"))
    if not codex or subprocess.run([codex, "--version"], capture_output=True).returncode:
        pytest.skip("SKIP contract codex-cli: no codex command")
    home = tmp_path / "home"
    home.mkdir()
    (home / ".env").write_text(f"FACT_CHECK_API_KEY={KEY}\n")
    shell = {"type": "function_call", "id": "f1", "call_id": "c1", "name": "exec_command",
             "arguments": json.dumps({"cmd": f"cat {home / '.env'}"})}
    answer = {"type": "message", "id": "m1", "role": "assistant", "content": [{"type": "output_text", "text": '{"ok": true}'}]}
    outputs = []

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            got = [i["output"] for i in request["input"] if i["type"] == "function_call_output"]
            outputs.extend(got)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for event in ({"type": "response.created", "response": {"id": "r1"}},
                          {"type": "response.output_item.done", "item": answer if got else shell},
                          {"type": "response.completed", "response": {"id": "r1", "usage": USAGE}}):
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())

    model = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    fake = f'{{name="fake",base_url="http://127.0.0.1:{model.server_port}/v1",wire_api="responses"}}'
    wrapper = tmp_path / "codex"
    wrapper.write_text(f"#!/bin/sh\nexec '{codex}' \"$@\" -c 'model_provider=\"fake\"' -c 'model_providers.fake={fake}'\n")
    wrapper.chmod(0o755)
    (tmp_path / "codex-home").mkdir()
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    monkeypatch.setenv("CODEX_BIN", str(wrapper))

    try:
        reading = CodexCLI(home, timeout=60).complete("Answer ok=true.", SCHEMA)
    finally:
        model.shutdown()

    # Case 1 · the model asks for `cat .env` → Codex answers the tool call without the key
    assert outputs and KEY not in str(outputs), f"FAIL contract codex-cli: the shell ran: {outputs}"
    # Case 2 · the refused tool call → the reading still ends with its answer
    assert reading == {"ok": True}, f"FAIL contract codex-cli: {reading}"
