import datetime as dt
import json
import time

from fieldbook_memory import savings


def test_packs_logged_and_reported(bracket, monkeypatch):
    from fieldbook_memory import server
    monkeypatch.setattr(server, "_m", lambda: bracket)
    server.memory_context("why C3D10M for the bracket fillets?", agent="plan")
    server.memory_context("write a haiku about spring")
    s = savings.compute(bracket, 30)
    assert s["packs"] == 2 and s["empty_packs"] == 1
    assert s["tokens_full_vault"] > s["tokens_injected"] > 0 and s["reduction"] > 1
    assert set(s["by_agent"]) == {"plan", "mcp"}
    text = savings.render(s)
    assert "Packs served: 2" in text and "not billed cost" in text and "leaves this machine" in text
    rows = [json.loads(x) for x in bracket.usage.log_path.read_text(encoding="utf-8").splitlines()]
    packs = [r for r in rows if r["ev"] == "pack"]
    assert all("text" not in r and "query" not in r for r in packs)      # sizes only


def test_daemon_logs_pack(bracket):
    import io
    from fieldbook_memory.daemon import Daemon
    d = Daemon(bracket.root, out=io.StringIO())
    d.context(query="bracket fillet mesh", agent="plan")
    assert savings.compute(d.mem, 30)["by_agent"]["plan"]["packs"] == 1


def test_used_rate_and_never_used(bracket, monkeypatch):
    m = bracket
    m.usage.injected("s1", ["D-0001", "V-0001"], "build", "q")
    m.usage.used("s1", ["D-0001"], "memory_get")
    m.usage.flush(force=True)
    old = (dt.date.today() - dt.timedelta(days=200)).isoformat()
    e = m.store.get("V-0001")
    e.created = old + "T00:00:00Z"
    m.store._write(e)
    s = savings.compute(m, 30)
    assert s["injected_ids"] == 2 and s["used_ids"] == 1 and s["used_rate"] == 0.5
    assert any(r["id"] == "V-0001" for r in s["never_used"])
    assert any(r["id"] == "D-0001" for r in s["most_used"])


def test_window_and_empty(bracket):
    s = savings.compute(bracket, 999)
    assert s["days"] == 30 and s["packs"] == 0
    assert "No packs served" in savings.render(s)
    bracket.usage._log({"ev": "pack", "a": "x", "q": "", "tok": 10, "n": 1, "vt": 100})
    lines = bracket.usage.log_path.read_text(encoding="utf-8").splitlines()
    r = json.loads(lines[-1])
    r["t"] = time.time() - 40 * 86400
    bracket.usage.log_path.write_text("\n".join(lines[:-1] + [json.dumps(r)]) + "\n", encoding="utf-8")
    assert savings.compute(bracket, 30)["packs"] == 0
