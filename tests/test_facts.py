import json

from fieldbook_memory.config import set_setting
from fieldbook_memory.observer import facts
from fieldbook_memory.observer.pipeline import process_session
from fieldbook_memory.observer.preprocess import Batch, Msg


def _batch(*texts):
    return Batch(msgs=[Msg(ref=f"m{i + 1}", seq=i + 1, mid=str(i), speaker=sp, text=t)
                       for i, (sp, t) in enumerate(texts)])


class FactLLM:
    """Answers the fact prompt with a script; anything else gets an empty JSON object."""
    can_chat, can_embed, model = True, False, "fake"

    def __init__(self, script):
        self.script, self.calls = script, 0

    def chat_json(self, system, user, max_tokens=None):
        if system.startswith("You extract facts"):
            self.calls += 1
            s = self.script
            return json.loads(json.dumps(s(user) if callable(s) else s))
        return {}


B = _batch(("user", "Heads up: the staging database moved to db-02 yesterday, and Sam owns the export job now."),
           ("assistant", "Noted. I will point the config at db-02."))


def test_extract_keeps_quoted_facts_and_drops_invented_ones():
    llm = FactLLM({"facts": [
        {"msg": "m1", "quote": "the staging database moved to db-02", "subject": "staging database host",
         "fact": "The staging database moved to db-02 on 2026-05-02."},
        {"msg": "m1", "quote": "Sam owns the export job", "subject": "export job owner",
         "fact": "Sam owns the export job."},
        {"msg": "m1", "quote": "the database runs Postgres 17", "subject": "database version",
         "fact": "The database runs Postgres 17."},                   # quote not in the message
        {"msg": "m9", "quote": "Sam owns the export job", "subject": "x", "fact": "Bad reference."}]})
    out, info = facts.extract(llm, B, "2026-05-03")
    assert [f["subject"] for f in out] == ["staging database host", "export job owner"]
    assert info["dropped"] == 2


def test_extract_survives_model_errors():
    class Broken(FactLLM):
        def chat_json(self, *a, **k):
            raise ConnectionError("down")
    out, info = facts.extract(Broken({}), B)
    assert out == [] and "down" in info["error"]
    assert facts.extract(None, B)[0] == []


def test_save_dedupes_and_supersedes_by_subject(mem):
    f1 = {"msg": "m1", "speaker": "user", "quote": "moved to db-02", "subject": "Staging database host",
          "fact": "The staging database is on db-02."}
    ids = facts.save(mem, [f1], "ses1", "2026-05-03")
    assert len(ids) == 1 and facts.save(mem, [f1], "ses1", "2026-05-03") == []
    f2 = {**f1, "quote": "moved to db-03", "fact": "The staging database is on db-03."}
    new = facts.save(mem, [f2], "ses2", "2026-06-01")[0]
    old = mem.store.get(ids[0])
    assert old.status == "superseded" and old.superseded_by == new
    e = mem.store.get(new)
    assert e.kind == "fact" and e.valid_from == "2026-06-01" and not e.exportable and e.supersedes == ids[0]
    assert "> moved to db-03" in e.body


def test_facts_are_found_but_stay_out_of_agents_md_and_exports(mem):
    facts.save(mem, [{"msg": "m1", "speaker": "user", "quote": "Sam owns the export job",
                      "subject": "export job owner", "fact": "Sam owns the nightly export job."}], "s", "2026-05-03")
    pack = mem.context_pack("who owns the nightly export job?")
    assert any(mem.graph.nodes[i].kind == "fact" for i in pack.ids if i in mem.graph.nodes)
    from fieldbook_memory import agents_md, export
    assert all(e.kind != "fact" for e in agents_md._active(mem.store.all()))
    assert all(r.get("id", "").startswith("F-") is False for r in export.rows(mem.graph, kinds=["fact"]))
    assert export.rows(mem.graph, kinds=["fact"]) == []
    assert mem.store.get("F-0001").kind == "fact"


def test_enabled_setting_and_env(mem, monkeypatch):
    assert facts.enabled(mem.cfg)
    monkeypatch.setenv("FIELDBOOK_FACTS", "0")
    assert not facts.enabled(mem.cfg)
    monkeypatch.setenv("FIELDBOOK_FACTS", "")
    mem.cfg.observer.facts = False
    assert not facts.enabled(mem.cfg)


def test_facts_control_writes_project_toml(mem):
    (mem.store.mem_dir).mkdir(parents=True, exist_ok=True)
    assert "turned off" in mem.facts_control("off")
    text = (mem.store.mem_dir / "project.toml").read_text()
    assert "[observer]" in text and "facts = false" in text
    assert "off" in mem.facts_control("status")
    assert "turned on" in mem.facts_control("on")
    assert "facts = true" in (mem.store.mem_dir / "project.toml").read_text()
    assert "must be" in mem.facts_control("sideways")


def test_set_setting_keeps_comments(tmp_path):
    p = tmp_path / "p.toml"
    p.write_text("# top\n[observer]\nenabled = true  # keep\n\n[retrieval]\ngraph = \"bfs\"\n")
    set_setting(p, "observer", "facts", "false")
    set_setting(p, "retrieval", "graph", "\"ppr\"")
    set_setting(p, "new", "x", "1")
    t = p.read_text()
    assert "enabled = true  # keep\nfacts = false\n" in t and 'graph = "ppr"' in t and t.endswith("[new]\nx = 1\n")


def test_process_session_writes_facts_only_when_on(mem):
    script = {"facts": [{"msg": "m1", "quote": "Sam owns the export job", "subject": "export job owner",
                         "fact": "Sam owns the export job."}]}
    msgs = [{"mid": "a", "role": "user", "text": "Sam owns the export job, so ask him about the nightly run."},
            {"mid": "b", "role": "assistant", "text": "Will do."},
            {"mid": "c", "role": "user", "text": "Also keep the retries at three."}]
    llm = FactLLM(script)
    mem.inbox.append("s1", msgs, "", "s1")
    stats = process_session(mem, "s1", "compaction", llm, llm)
    assert len(stats.get("facts", [])) == 1 and llm.calls == 1
    mem.cfg.observer.facts = False
    llm2 = FactLLM(script)
    mem.inbox.append("s2", [{**m, "mid": m["mid"] + "2"} for m in msgs], "", "s2")
    stats = process_session(mem, "s2", "compaction", llm2, llm2)
    assert "facts" not in stats and llm2.calls == 0
