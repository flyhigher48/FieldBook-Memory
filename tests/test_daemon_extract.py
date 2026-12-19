import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from conftest import ROOT


def _spawn(root):
    env = dict(os.environ, PYTHONPATH=str(ROOT), MEMORY_GLOBAL_DIR="", PYTHONIOENCODING="utf-8")
    env.pop("MEMORY_PROJECT_DIR", None)
    return subprocess.Popen([sys.executable, "-m", "fieldbook_memory", "daemon"], cwd=root, env=env,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8")


def _call(p, rid, method, params=None):
    p.stdin.write(json.dumps({"id": rid, "method": method, "params": params or {}}) + "\n")
    p.stdin.flush()
    return json.loads(p.stdout.readline())


def test_daemon_protocol(bracket):
    p = _spawn(bracket.root)
    try:
        r = _call(p, 1, "ping")
        assert r["result"]["ok"] and r["result"]["root"] == str(bracket.root)
        r = _call(p, 2, "context", {"query": "bracket fillet mesh", "budget_tokens": 800})
        assert r["id"] == 2 and "D-0001" in r["result"]["ids"]
        assert r["result"]["text"].startswith("<project_memory>")
        r = _call(p, 3, "match_error", {"log_text": " ***ERROR: TOO MANY ATTEMPTS MADE FOR THIS INCREMENT"})
        assert r["result"]["ids"] == ["L-0001"]
        assert _call(p, 4, "nope")["error"].startswith("unknown method")
        p.stdin.write("not json\n")
        p.stdin.flush()
        assert json.loads(p.stdout.readline())["error"] == "invalid JSON"
        assert _call(p, 5, "config")["result"]["budget_tokens"] == 1500
        # warm latency (the M2 target is < 150 ms on Windows)
        t0 = time.perf_counter()
        for i in range(20):
            _call(p, 10 + i, "context", {"query": f"bolt contact {i}"})
        assert (time.perf_counter() - t0) / 20 < 0.15
    finally:
        p.stdin.close()
        p.wait(timeout=10)
    assert p.returncode == 0
    assert p.stdout.read() == ""       # nothing but protocol lines on stdout


def test_daemon_does_not_import_openai(bracket):
    code = ("import sys, io; from fieldbook_memory.daemon import Daemon; "
            "d = Daemon(out=io.StringIO()); d.context(query='bracket'); "
            "print('openai' in sys.modules)")
    env = dict(os.environ, PYTHONPATH=str(ROOT), MEMORY_GLOBAL_DIR="")
    out = subprocess.run([sys.executable, "-c", code], cwd=bracket.root, env=env,
                         capture_output=True, text=True, check=True).stdout.strip()
    assert out == "False"


# ---- mock OpenAI-compatible server ---------------------------------------------
DOC = ("Rig report 2026-03, page 12.\n\nAll four plate edges are simply supported by the rig clamps.\n\n"
       "Measured plate deflection 1.2 mm against 1.17 mm from Roark.")
CANDIDATES = {"candidates": [
    {"kind": "assumption", "title": "Plate edges simply supported", "state": "decided",
     "statement": "All four plate edges are simply supported.",
     "evidence": [{"msg": "m2", "speaker": "document", "quote": "All four plate edges are simply supported by the rig clamps."}],
     "links": [{"rel": "applies_to", "to": "part-bracket-rev-c"}]},
    {"kind": "verification", "title": "Plate deflection vs Roark", "state": "decided",
     "statement": "Measured deflection 1.2 mm vs 1.17 mm analytical.",
     "evidence": [{"msg": "m3", "speaker": "document", "quote": "Measured plate deflection 1.2 mm against 1.17 mm from Roark."}],
     "quantities": [{"name": "deflection", "value": 1.2, "unit": "mm", "passed": True}]},
    {"kind": "decision", "title": "Use S355 steel", "state": "decided", "statement": "Use S355.",
     "evidence": [{"msg": "m2", "speaker": "document", "quote": "the bracket is made of S355 steel"}]},
]}


class _Handler(BaseHTTPRequestHandler):
    fail_first = 0          # answer this many requests with 429 first
    seen: list = []

    def do_POST(self):
        n = int(self.headers.get("content-length", 0))
        req = json.loads(self.rfile.read(n))
        type(self).seen.append((self.path, req.get("model")))
        if type(self).fail_first > 0:
            type(self).fail_first -= 1
            data = b'{"error": {"message": "rate limited"}}'
            self.send_response(429)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path.endswith("/chat/completions"):
            system = req["messages"][0]["content"]
            if system.startswith("You review an engineering work session"):
                payload = CANDIDATES
            elif system.startswith("You check whether quoted evidence"):
                payload = {"supported": True, "reason": "quoted"}
            elif system.startswith("You compare a NEW candidate"):
                payload = {"contradicts": False, "reason": ""}
            else:
                payload = {}
            content = "<think>hmm</think>```json\n" + json.dumps(payload) + "\n```"
            body = {"id": "x", "object": "chat.completion", "created": 0, "model": req["model"],
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": content}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
        else:
            inputs = req["input"] if isinstance(req["input"], list) else [req["input"]]
            body = {"object": "list", "model": "mock-embed",
                    "data": [{"object": "embedding", "index": i,
                              "embedding": [1.0 if "bracket" in t.lower() else 0.1, len(t) % 7 / 7, 0.5]}
                             for i, t in enumerate(inputs)],
                    "usage": {"prompt_tokens": 1, "total_tokens": 1}}
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def mock_llm(monkeypatch):
    _Handler.fail_first, _Handler.seen = 0, []
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("MEMORY_LLM_BASE_URL", f"http://127.0.0.1:{srv.server_port}/v1")
    monkeypatch.setenv("MEMORY_LLM_MODEL", "mock-model")
    monkeypatch.setenv("MEMORY_BACKOFF_BASE", "0.01")
    yield srv
    srv.shutdown()


def test_extract_creates_checked_proposals(bracket, mock_llm):
    m = type(bracket)(bracket.root)       # picks up the LLM env
    out = m.extract(DOC, save=True, source={"doc": "Rig report 2026-03", "page": 12})
    assert out.startswith("Created 2 proposal(s)") and "quotes 1" in out, out
    assert [e for e in m.store.all() if e.status == "proposed"] == []      # no entries written
    doc = m.store.get("source_doc-rig-report-2026-03")
    assert doc.status == "accepted"
    v = next(p for p in m.proposals.list("open") if p.kind == "verification")
    assert v.checks.get("judge") == "pass"                                    # numbers → judge ran
    assert m.review_decide(v.id, "accept").startswith("Saved V-0002")
    ve = m.store.get("V-0002")
    assert ve.quantities[0]["unit"] == "mm"
    assert {"rel": "derived_from", "to": doc.id, "note": "p. 12"} in ve.links
    assert not any(x.startswith("ERROR") for x in m.lint())


def test_llm_backoff_on_429(mock_llm):
    from fieldbook_memory.llm import LLM
    _Handler.fail_first = 2
    llm = LLM.for_task("observer")
    assert llm.chat_json("You check whether quoted evidence supports a claim.", "x")["supported"] is True
    assert len(_Handler.seen) == 3 and llm.usage["calls"] == 1
    _Handler.fail_first, _Handler.seen = 10, []
    with pytest.raises(Exception):
        llm.chat("You check whether quoted evidence", "x")
    assert len(_Handler.seen) == 4                       # 1 + MEMORY_LLM_RETRIES (3)


def test_per_task_model_routing(vault, monkeypatch, mock_llm):
    from fieldbook_memory.core import Memory
    from fieldbook_memory import models
    (vault / ".agent-memory").mkdir()
    (vault / ".agent-memory" / "project.toml").write_text(
        '[models.observer]\nmodel = "small"\nmax_concurrency = 2\n'
        '[models.verify]\nmodel = "big"\nbase_url = "http://other:1/v1"\napi_key = "env:MY_KEY"\n',
        encoding="utf-8")
    monkeypatch.setenv("MY_KEY", "secret-1")
    m = Memory(vault)
    obs, ver, draft = m.llm_for("observer"), m.llm_for("verify"), m.llm
    assert obs.model == "small" and obs.base_url == mock_llm_url(mock_llm)     # base from legacy env
    assert obs.chat_ep.max_concurrency == 2
    assert ver.model == "big" and ver.base_url == "http://other:1/v1" and ver.chat_ep.api_key == "secret-1"
    assert draft.model == "small"                    # draft falls back to observer
    monkeypatch.setenv("MEMORY_DRAFT_MODEL", "drafty")
    assert models.resolve("draft", m.cfg.models).model == "drafty"
    assert models.resolve("embed", m.cfg.models) is None               # never falls back to chat
    monkeypatch.delenv("MEMORY_LLM_MODEL")
    assert models.resolve("observer", {}) is None


def mock_llm_url(srv):
    return f"http://127.0.0.1:{srv.server_port}/v1"


def test_hybrid_search_with_embeddings(bracket, mock_llm, monkeypatch):
    monkeypatch.setenv("MEMORY_EMBED_MODEL", "mock-embed")
    m = type(bracket)(bracket.root)
    pack = m.context_pack("bracket fillet mesh")
    assert "D-0001" in pack.ids
    assert (m.store.mem_dir / ".cache" / "index.sqlite").exists()


# ---- daemon: observer capture ------------------------------------------------------------
def test_daemon_observe_append_fast_and_queues(bracket):
    import io
    from fieldbook_memory.daemon import Daemon
    d = Daemon(bracket.root, out=io.StringIO())
    msgs = [{"mid": f"m{i}", "role": "user" if i % 2 else "assistant", "text": f"message {i} " * 30}
            for i in range(20)]
    d.observe_append("ses_a", msgs[:10], "", "ses_a")            # warm
    t0 = time.perf_counter()
    r = d.observe_append("ses_a", msgs[10:], "idle", "ses_a")
    assert (time.perf_counter() - t0) < 0.02
    assert r["appended"] == 10 and r["queued"] == "idle"
    assert d.worker.queued()[0]["session"] == "ses_a"
    st = d.observe_status()
    assert st["inbox_depth"] == 20 and st["worker"]["queued"]
    # the worker (own Memory) journals without a model and leaves extraction for later
    d.worker.run_once()
    assert d.mem.inbox.cursor("ses_a", "journaled") == 20
    assert d.worker._jobs == {}
    # pause drops captures
    bracket.observer_control("pause")
    assert d.observe_append("ses_a", [{"mid": "z", "role": "user", "text": "x"}], "idle")["paused"]
    bracket.observer_control("resume")


def test_daemon_catch_up_on_start(bracket):
    import io
    from fieldbook_memory.daemon import Daemon
    bracket.inbox.append("old", [{"mid": "1", "role": "user", "text": "left over"}], "", "old")
    d = Daemon(bracket.root, out=io.StringIO())
    d.start_observer()
    try:
        deadline = time.monotonic() + 10      # slow CI runners
        while d.mem.inbox.cursor("old", "journaled") != 1 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert d.mem.inbox.cursor("old", "journaled") == 1
    finally:
        d.worker.stop()


def test_daemon_protocol_observe(bracket):
    p = _spawn(bracket.root)
    try:
        r = _call(p, 1, "observe_append", {"session_id": "s1", "root_id": "s1", "trigger": "",
                                            "messages": [{"mid": "a", "role": "user", "text": "hi"}]})
        assert r["result"]["appended"] == 1
        assert _call(p, 2, "observe_status")["result"]["inbox_depth"] >= 0
        assert _call(p, 3, "config")["result"]["observer"] is True
    finally:
        p.stdin.close()
        p.wait(timeout=30)
    assert p.returncode == 0
