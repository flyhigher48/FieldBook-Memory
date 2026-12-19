"""v0.4 R3: query planner, reranker, agent profiles, pack format v2, usage signal."""
import time
from types import SimpleNamespace

from fieldbook_memory import planner, rerank, retrieval, temporal


def _set(m, eid, **kw):
    e = m.store.get(eid)
    for k, v in kw.items():
        setattr(e, k, v)
    m.store.save(e)


# ---- planner ----------------------------------------------------------------------------------
def test_planner_entities_aliases_paths_intent(bracket):
    g = bracket.graph
    p = planner.plan("why does BRK-C use C3D10M? see models/bracket_static.inp", g)
    assert p.entities[0] == "part-bracket-rev-c"
    assert "model_file-bracket-static-inp" in p.entities          # file name as entity name
    assert p.paths == ["models/bracket_static.inp"]
    assert p.intent == "why" and p.kinds == ("decision", "assumption")
    assert planner.plan("the job fails with too many attempts", g).intent == "error"
    assert planner.plan("is the bracket mesh converged?", g).intent == "status"
    assert planner.plan("how should we run a datacheck before submitting?", g).intent == "how"
    h = planner.plan("what did we use previously for the bracket rev c, before the change?", g)
    assert h.history and h.intent == "history"
    assert planner.plan("decisions as of 2026-03-01", g).as_of == "2026-03-01"
    ids = planner.plan("does D-0001 still hold?", g)
    assert ids.ids == ["D-0001"]


def test_planner_longest_match_and_offtopic(bracket):
    m = bracket
    m.entity_upsert("part", "Bracket")              # a shorter, overlapping name
    p = planner.plan("check the bracket rev c fillet", m.graph)
    assert p.entities == ["part-bracket-rev-c"]      # longest match wins at a position
    assert planner.plan("write a haiku about spring", m.graph).offtopic
    assert not planner.plan("write a haiku about BRK-C", m.graph).offtopic   # names an entity


def test_offtopic_pack_is_empty_even_when_words_match(bracket):
    m = bracket
    m.record_lesson("Spring element stiffness too low", "spring elements too soft", fix="raise K",
                    applies_to=["part-bracket-rev-c"])
    assert m.context_pack("spring element stiffness").ids
    pack = m.context_pack("write a haiku about spring")
    assert pack.ids == [] and "Constants:" in pack.text


def test_llm_planner_is_bounded(bracket, monkeypatch):
    class Slow:
        can_chat = True

        def chat_json(self, *a, **k):
            time.sleep(2)
            return {"intent": "status"}
    bracket.cfg.retrieval.llm_planner = True
    t0 = time.perf_counter()
    p = planner.plan("tell me about the bracket", bracket.graph, bracket.cfg, Slow())
    assert time.perf_counter() - t0 < 1.0 and p.source == "rules"

    class Fast:
        can_chat = True

        def chat_json(self, *a, **k):
            return {"intent": "status", "entities": ["Bracket Rev C"]}
    p = planner.plan("tell me about the thing", bracket.graph, bracket.cfg, Fast())
    assert p.source == "llm" and p.intent == "status" and p.entities == ["part-bracket-rev-c"]


# ---- retrieval behaviour ------------------------------------------------------------------------
def test_intent_prefers_kinds(bracket):
    sel, why = retrieval.select("bracket fillet contact stalls attempts fails", bracket.graph, bracket.cfg)
    assert "intent error" in why
    lesson, decision = sel["L-0001"], sel.get("D-0001")
    assert decision is None or lesson.rank > decision.rank


def test_expired_entries_excluded_unless_history(bracket):
    m = bracket
    _set(m, "A-0001", valid_until="2026-01-01")             # accepted, but its validity ended
    assert "A-0001" not in m.context_pack("fixed support bolt holes").ids
    hist = m.context_pack("what was the previous support assumption at the bolt holes, before the change?")
    assert "A-0001" in hist.ids


def test_history_question_finds_superseded_entry(bracket):
    m = bracket
    m.record_decision("Use C3D10HS for bracket fillets", "C3D10HS in the fillet", supersedes="D-0001",
                      applies_to=["part-bracket-rev-c"])
    now = m.context_pack("which element did we use for the bracket fillets?")
    assert "D-0002" in now.ids and "D-0001" not in now.ids
    old = m.context_pack("which element did we use previously for the bracket fillets?")
    assert "D-0001" in old.ids
    assert "[superseded" in old.text and "→ D-0002" in old.text


def test_agent_profile_filters_kinds_and_budget(bracket):
    m = bracket
    build = m.context_pack("bracket fillet contact stalls C3D10M", agent="build")
    kinds = {m.graph.nodes[i].kind for i in build.ids}
    assert kinds <= {"practice", "lesson", "entity"} and "L-0001" in build.ids
    plan = m.context_pack("bracket fillet contact stalls C3D10M", agent="plan")
    assert "L-0001" not in plan.ids and "D-0001" in plan.ids
    assert m.cfg.profile("plan")["budget"] == 1800
    assert m.cfg.profile("unknown-agent")["name"] == "*"


def test_profile_max_level(bracket):
    m = bracket
    _set(m, "D-0001", level="restricted")
    m.cfg.agent_profiles["reviewer"] = {"max_level": "internal"}
    assert "D-0001" not in m.context_pack("bracket fillet C3D10M", agent="reviewer").ids
    assert "D-0001" in m.context_pack("bracket fillet C3D10M").ids


def test_pack_v2_layout(bracket):
    m = bracket
    m.record_assumption("Bolt holes are pinned, not fixed", "Pinned supports at holes", force=True,
                        links=[{"rel": "contradicts", "to": "A-0001"}])
    t = m.context_pack("check BRK-C").text
    lines = t.splitlines()
    assert lines[1].startswith("Constants:") and lines[2] == "Warnings:"
    assert any("contradicts" in ln and ln.startswith("- ⚠") for ln in lines[3:5])
    assert "●" in t                                               # confidence dots
    assert "Cite memory IDs you rely on." in t
    # warnings survive a tiny budget
    small = m.context_pack("check BRK-C", budget_tokens=90).text
    assert "Warnings:" in small or not m.context_pack("check BRK-C", budget_tokens=90).ids


def test_usage_factor_moves_rank(bracket):
    m = bracket
    q = "check BRK-C"
    base = retrieval.select(q, m.graph, m.cfg, usage=m.usage)[0]["A-0001"].rank
    for i in range(20):
        m.usage.injected(f"s{i}", ["A-0001"], "", q)
    low = retrieval.select(q, m.graph, m.cfg, usage=m.usage)[0]["A-0001"].rank
    assert low < base
    for i in range(20):
        m.usage.used(f"s{i}", ["A-0001"], "tool")
    high = retrieval.select(q, m.graph, m.cfg, usage=m.usage)[0]["A-0001"].rank
    assert high > low


# ---- reranker -----------------------------------------------------------------------------------
def _cands(n, flat=True):
    return [(f"D-{i:04d}", f"text {i}", 1.0 if flat else 10.0 / (i + 1)) for i in range(1, n + 1)]


def test_rerank_none_and_llm_gating():
    cfg = SimpleNamespace(reranker="none", rerank_timeout_s=1.5)
    ids = [c[0] for c in _cands(15)]
    assert rerank.rerank("q", _cands(15), cfg)[0] == ids

    class L:
        can_chat = True
        calls = 0

        def chat_json(self, *a, **k):
            L.calls += 1
            return {"ranked": ["D-0015", "X-9999", "D-0003"]}     # X-9999 is invented
    cfg.reranker = "llm"
    assert rerank.rerank("q", _cands(10), cfg, L())[0] == [c[0] for c in _cands(10)]   # ≤ 12: skipped
    assert rerank.rerank("q", _cands(15, flat=False), cfg, L())[0] == ids               # not flat: skipped
    assert L.calls == 0
    order, note = rerank.rerank("q2", _cands(15), cfg, L())
    assert order[:2] == ["D-0015", "D-0003"] and "X-9999" not in order and sorted(order) == sorted(ids)
    order2, note2 = rerank.rerank("q2", _cands(15), cfg, L())
    assert order2 == order and "cached" in note2 and L.calls == 1


def test_rerank_timeout_and_failure_keep_order():
    cfg = SimpleNamespace(reranker="llm", rerank_timeout_s=0.2)

    class Slow:
        can_chat = True

        def chat_json(self, *a, **k):
            time.sleep(1)
            return {"ranked": []}
    ids = [c[0] for c in _cands(15)]
    order, note = rerank.rerank("slow q", _cands(15), cfg, Slow())
    assert order == ids and "timed out" in note
    cfg.reranker = "http"
    cfg.http_url = ""
    order, note = rerank.rerank("http q", _cands(15), cfg)
    assert order == ids and "failed" in note


def test_rerank_http_backend():
    import http.server
    import json
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            n = len(body["documents"])
            out = {"results": [{"index": i, "relevance_score": i} for i in range(n)]}   # reverse order
            data = json.dumps(out).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cfg = SimpleNamespace(reranker="http", rerank_timeout_s=2.0, http_model="m",
                              http_url=f"http://127.0.0.1:{srv.server_port}/rerank")
        order, note = rerank.rerank("http", _cands(4), cfg)
        assert order == ["D-0004", "D-0003", "D-0002", "D-0001"] and note == "reranked (http)"
    finally:
        srv.shutdown()


def test_daemon_context_agent_and_proto(bracket):
    from fieldbook_memory.daemon import Daemon
    d = Daemon(bracket.root)
    assert d.ping()["proto"] == 2
    r = d.context("bracket fillet contact stalls C3D10M", agent="build")
    assert "D-0001" not in r["ids"] and "L-0001" in r["ids"]


def test_entity_focus_demotes_entries_about_other_entities(bracket):
    m = bracket
    m.entity_upsert("part", "Hinge Arm")
    m.record_lesson("Contact chatter stalls the hinge arm job", "hinge arm job stalls on contact",
                    fix="add contact stabilization", applies_to=["part-hinge-arm"], force=True)
    # L-0002 matches the words best, but it is about another part: it ranks below L-0001
    ids = m.context_pack("contact stalls the BRK-C job").ids
    assert ids.index("L-0001") < ids.index("L-0002")
    other = m.context_pack("contact stalls the hinge arm job").ids
    assert "L-0002" in other and ("L-0001" not in other or other.index("L-0002") < other.index("L-0001"))
