import json

import pytest

from fieldbook_memory import bench_longmem as bl

LME = [{
    "question_id": "q1", "question_type": "single-session-user", "question": "What breed is my dog?",
    "answer": "a border collie", "question_date": "2023/06/10 (Sat) 10:00",
    "answer_session_ids": ["s2"], "haystack_session_ids": ["s1", "s2"],
    "haystack_dates": ["2023/05/01 (Mon) 09:00", "2023/06/01 (Thu) 09:00"],
    "haystack_sessions": [
        [{"role": "user", "content": "Can you suggest a pasta recipe with tomatoes?"},
         {"role": "assistant", "content": "Try a simple marinara with garlic and basil."}],
        [{"role": "user", "content": "My dog Max, a border collie, needs more exercise. Any ideas?", "has_answer": True},
         {"role": "assistant", "content": "Herding games and long runs suit a border collie."}]]},
    {"question_id": "q2_abs", "question_type": "single-session-user", "question": "What is my hamster called?",
     "answer": "You did not mention a hamster.", "question_date": "2023/06/10 (Sat) 10:00",
     "answer_session_ids": ["s9_abs"], "haystack_session_ids": ["s1"],
     "haystack_dates": ["2023/05/01 (Mon) 09:00"],
     "haystack_sessions": [[{"role": "user", "content": "Can you suggest a pasta recipe?"},
                            {"role": "assistant", "content": "Marinara."}]]}]

LOCOMO = [{"sample_id": "conv-x", "conversation": {
    "speaker_a": "Ana", "speaker_b": "Ben",
    "session_1_date_time": "1:56 pm on 8 May, 2023",
    "session_1": [{"speaker": "Ana", "dia_id": "D1:1", "text": "I started pottery classes last week."},
                  {"speaker": "Ben", "dia_id": "D1:2", "text": "Nice! I am training for a marathon."}],
    "session_2_date_time": "10:00 am on 20 May, 2023",
    "session_2": [{"speaker": "Ana", "dia_id": "D2:1", "text": "My pottery teacher praised my vase.",
                   "blip_caption": "a blue vase"}]},
    "qa": [{"question": "What class did Ana start?", "answer": "pottery", "evidence": "['D1:1']", "category": "4"},
           {"question": "What did Ben win?", "evidence": "['D1:2']", "category": "5",
            "adversarial_answer": "a medal"}]}]


@pytest.fixture
def benchdir(tmp_path, monkeypatch):
    monkeypatch.setenv("FIELDBOOK_BENCH_DIR", str(tmp_path / "bench"))
    monkeypatch.setenv("FIELDBOOK_EMBED", "none")
    for name, data in (("longmemeval-oracle", LME), ("locomo", LOCOMO)):
        p = bl.path_of(name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")
    return tmp_path / "bench"


def test_load_longmemeval():
    ps = bl.load_longmemeval(LME)
    q = ps[0]["questions"][0]
    assert q["date"] == "2023-06-10" and q["evid_sessions"] == ["s2"] and q["evid_turns"] == ["s2#0"]
    a = ps[1]["questions"][0]
    assert a["abstain"] and a["evid_sessions"] == [] and a["type"].endswith("/abs")


def test_load_locomo():
    p = bl.load_locomo(LOCOMO)[0]
    assert [s["date"] for s in p["sessions"]] == ["2023-05-08", "2023-05-20"]
    assert "blue vase" in p["sessions"][1]["turns"][0]["text"]
    q1, q2 = p["questions"]
    assert q1["type"] == "single-hop" and q1["evid_sessions"] == ["D1"] and q1["evid_turns"] == ["D1:1"]
    assert q2["abstain"] and q2["type"] == "adversarial" and "Not mentioned" in q2["answer"]


def test_units_pair_turns_and_journals():
    p = bl.load_longmemeval(LME)[0]
    turns = bl._units(p, "turns")
    assert len(turns) == 2 and turns[1]["tids"] == ["s2#0", "s2#1"]
    j = bl._units(p, "journal")
    assert len(j) == 2 and j[1]["kind"] == "journal" and "Asked: My dog Max" in j[1]["body"]


def test_sample_is_stratified_and_stable():
    ps = bl.load_locomo(LOCOMO)
    a = bl.sample(ps, 2)
    assert {q["type"] for _, q in a} == {"single-hop", "adversarial"}
    assert [q["qid"] for _, q in a] == [q["qid"] for _, q in bl.sample(ps, 2)]


def test_score_retrieval():
    mapping = {"D-1": {"sid": "a", "tids": ["a#0"]}, "D-2": {"sid": "b", "tids": ["b#0", "b#1"]}}
    q = {"qid": "x", "type": "t", "abstain": False, "evid_sessions": ["b"], "evid_turns": ["b#0", "c#0"]}
    r = bl.score_retrieval(q, ["D-1", "D-2"], mapping, 50)
    assert r["sess_all"] == 1.0 and r["turn_recall"] == 0.5 and 0 < r["ndcg@10"] < 1
    ab = bl.score_retrieval({**q, "abstain": True}, [], mapping, 0)
    assert ab["empty_ok"] is True


def test_run_retrieval_end_to_end(benchdir):
    res = bl.run("longmemeval-oracle", "turns", ["bm25"], n=0, log=lambda *_: None)
    s = res["arms"]["bm25"]
    assert s["questions"] == 2 and s["sess_all"] == 1.0
    assert (benchdir / "vaults" / "longmemeval-oracle" / "turns" / "q1" / ".bench-map.json").exists()
    res = bl.run("locomo", "journal", ["bm25"], n=0, log=lambda *_: None)
    assert res["arms"]["bm25"]["questions"] == 2
    assert "| bm25 |" in bl.render(res)


def test_clock_restores():
    from fieldbook_memory import retrieval, temporal
    before = (temporal.parse_when, retrieval._recency, retrieval.journal_weight)
    with bl.clock("2023-06-10"):
        assert temporal.parse_when("what did I do last week?")["as_of"].startswith("2023-06")
    assert (temporal.parse_when, retrieval._recency, retrieval.journal_weight) == before


def test_f1_and_judge_prompt():
    assert bl.f1("The pottery class", "pottery") == pytest.approx(2 * 0.5 / 1.5)
    q = {"q": "Q?", "answer": "A", "type": "temporal-reasoning", "abstain": False}
    assert "off-by-one" in bl.judge_prompt(q, "R")
    assert "unanswerable" in bl.judge_prompt({**q, "abstain": True}, "R")


def _fake(replies):
    """replies[0] answers questions, replies[-1] answers judge prompts."""
    sent = []

    def transport(body):
        sent.append(json.loads(body))
        judge = "yes or no only" in sent[-1]["messages"][-1]["content"]
        return {"choices": [{"message": {"content": replies[-1] if judge else replies[0]}}]}
    return transport, sent


def test_client_privacy_cache_and_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("FIELDBOOK_PRIVACY_DENY", "secret-person-name")
    t, sent = _fake(["ok"])
    c = bl.ChatClient("m", key="k", max_calls=2, transport=t, cache_dir=tmp_path)
    assert c.chat("sys", "hello") == "ok"
    assert c.chat("sys", "hello") == "ok" and c.cached == 1 and len(sent) == 1
    assert sent[0]["temperature"] == 0 and sent[0]["model"] == "m"
    with pytest.raises(bl.Blocked):
        c.chat("sys", "about Secret-Person-Name")
    assert c.blocked == 1 and len(sent) == 1
    c.chat("sys", "two")
    with pytest.raises(bl.BudgetExhausted):
        c.chat("sys", "three")


def test_deny_list_has_home():
    from pathlib import Path
    assert str(Path.home()) in bl.deny_list()


def test_run_qa_with_fake_model(benchdir, tmp_path):
    t, sent = _fake(["A border collie.", "yes"])
    c = bl.ChatClient("m", key="k", transport=t, cache_dir=tmp_path / "c")
    res = bl.run("longmemeval-oracle", "turns", ["bm25"], n=0, qa=True, qa_arms=["no-memory", "bm25"],
                 client=c, judge=c, log=lambda *_: None)
    assert res["arms"]["bm25"]["qa_accuracy"] == 1.0 and res["qa"]["calls"] == len(sent)
    assert res["qa"]["calls"] + res["qa"]["cached"] == 8
    notes = [m["content"] for b in sent for m in b["messages"] if "dog Max, a border collie" in m["content"]]
    assert notes, "the bm25 arm sends the retrieved turn text"
    assert all("Current date: 2023-06-10" in b["messages"][1]["content"]
               for b in sent if b["messages"][1]["content"].startswith("The conversations"))


def test_names_and_links():
    assert bl._names("Then I took Luna to Portland with Emily Clark. Thanks!") == {"Luna", "Portland", "Emily Clark"}
    units = [{"sid": "a", "text": "I met Luna today."}, {"sid": "a", "text": "ok"},
             {"sid": "b", "text": "Then Luna was sick."}] + [{"sid": "c", "text": "x"}] * 100
    ids = [f"D-{i:05d}" for i in range(len(units))]
    links, ents = bl._links(units, ids, "both")
    assert {"rel": "related", "to": "D-00001"} in links[0]
    assert ents == {"topic-luna": "Luna"} and {"rel": "applies_to", "to": "topic-luna"} in links[2]


def test_run_with_links_builds_entities(benchdir):
    res = bl.run("locomo", "turns", ["bm25", "ppr"], n=0, log=lambda *_: None, links="session")
    assert res["links"] == "session" and "session links" in bl.render(res)


class _FakePlanner:
    can_chat = True

    def chat_json(self, system, user, max_tokens=None):
        return {"queries": [user, "pottery classes", "marathon training"]}


def test_decompose_and_merge(benchdir):
    from fieldbook_memory import planner
    assert planner.decompose("Q?", _FakePlanner()) == ["pottery classes", "marathon training"]
    assert planner.decompose("Q?", None) == []
    root = benchdir / "v"
    p = bl.load("locomo")[0]
    bl.build(p, "turns", root)
    from fieldbook_memory.core import Memory
    m = Memory(root)
    bl.apply_arm(m, "bm25+dec", None, _FakePlanner())
    pack = m.context_pack("What hobbies did Ana and Ben pick up?", 2000)
    assert pack.plan.subqueries == ["pottery classes", "marathon training"]
    assert {"D-00001", "D-00002"} <= set(pack.ids)


def test_endpoint_from_env(monkeypatch):
    for k in ("FIELDBOOK_BENCH_BASE_URL", "FIELDBOOK_BENCH_MODEL", "FIELDBOOK_BENCH_API_KEY",
              "MEMORY_LLM_BASE_URL", "MEMORY_LLM_MODEL", "MEMORY_LLM_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert bl.endpoint() == ("", "", "")
    monkeypatch.setenv("MEMORY_LLM_BASE_URL", "http://127.0.0.1:8080/v1")
    monkeypatch.setenv("MEMORY_LLM_MODEL", "local-model")
    assert bl.endpoint() == ("http://127.0.0.1:8080/v1", "local-model", "")
    monkeypatch.setenv("FIELDBOOK_BENCH_MODEL", "bench-model")
    assert bl.endpoint(model="flag-model")[1] == "flag-model" and bl.endpoint()[1] == "bench-model"


def test_client_needs_an_endpoint(monkeypatch, tmp_path):
    for k in ("FIELDBOOK_BENCH_BASE_URL", "FIELDBOOK_BENCH_MODEL", "MEMORY_LLM_BASE_URL", "MEMORY_LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    c = bl.ChatClient(cache_dir=tmp_path)
    with pytest.raises(bl.BudgetExhausted, match="no endpoint"):
        c.chat("s", "u")


def test_no_provider_is_built_in():
    import inspect
    src = inspect.getsource(bl).lower()
    assert "openrouter" not in src and "deepseek" not in src and "nemotron" not in src


class _FactsFake:
    can_chat, model = True, "fake"

    def chat_json(self, system, user, max_tokens=None):
        if "pottery" in user:
            return {"facts": [{"msg": "m1", "quote": "I started pottery classes", "subject": "Ana hobby",
                               "fact": "Ana started pottery classes in May 2023."}]}
        return {"facts": []}


def test_build_facts_uses_observer_extraction(benchdir):
    p = bl.load("locomo")[0]
    mapping = bl.build_facts(p, benchdir / "fv", _FactsFake(), "fake")
    (eid, u), = mapping.items()
    assert eid.startswith("F-") and u["sid"] == "D1" and u["tids"] == ["D1:1"]
    assert "pottery" in u["text"]


def test_cache_ignores_half_written_file(tmp_path):
    t, sent = _fake(["fresh answer"])
    c = bl.ChatClient("m", key="k", transport=t, cache_dir=tmp_path / "c")
    payload = {"model": "m", "temperature": 0, "max_tokens": 64,
               "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]}
    key = bl.hashlib.sha256(bl.json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / f"{key}.json").write_text("", encoding="utf-8")   # another worker mid-write
    assert c.chat("s", "u", max_tokens=64) == "fresh answer"
    assert len(sent) == 1 and c.cached == 0
    assert c.chat("s", "u", max_tokens=64) == "fresh answer" and c.cached == 1   # now a complete file
    assert not list((tmp_path / "c").glob("*.tmp"))
