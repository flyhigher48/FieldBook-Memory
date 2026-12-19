from fieldbook_memory import bench_knowledge as bk


def test_dataset_is_consistent():
    projects = bk.load_projects()
    assert {p["project"]["name"] for p in projects} == {"fea", "payments", "research"}
    for p in projects:
        keys = {n["key"] for n in p["note"]}
        assert len(keys) == len(p["note"]), "duplicate note keys"
        ents = {f"{e['type']}:{e['name']}" for e in p.get("entity", [])}
        for n in p["note"]:
            assert n.get("q"), f"{n['key']} has no question"
            assert n.get("supersedes", "") in keys | {""}
            for _rel, t in n.get("links", []):
                assert t in keys, (n["key"], t)
            for ref in n.get("applies_to", []):
                assert ref in ents, (n["key"], ref)
    qs = bk.questions(projects)
    for name, rows in qs.items():
        assert any(r["type"] == "abstain" for r in rows)
        assert all(r["split"] in ("dev", "test") for r in rows)
        assert any(r["split"] == "test" for r in rows) and any(r["split"] == "dev" for r in rows)


def test_run_one_project(tmp_path):
    res = bk.run(["no-memory", "full-vault", "bm25"], project_names=["research"], vault_dir=tmp_path)
    arms = res["arms"]
    assert arms["no-memory"]["recall"] == 0 and arms["no-memory"]["abstain_correct"] == 1
    assert arms["full-vault"]["recall"] == 1 and arms["full-vault"]["abstain_correct"] == 0
    s = arms["bm25"]
    assert 0 < s["recall"] <= 1 and s["tokens_mean"] < arms["full-vault"]["tokens_mean"]
    assert "Knowledge benchmark" in bk.render(res)
    # cached: a second run reuses the built vault
    stamp = (tmp_path / "research" / ".bench-build").read_text()
    bk.run(["bm25"], project_names=["research"], vault_dir=tmp_path)
    assert (tmp_path / "research" / ".bench-build").read_text() == stamp


def test_score_rules():
    keys = {"new": "D-0002", "old": "D-0001", "a": "A-0001", "b": "A-0002"}
    cur = {"project": "x", "q": "q", "type": "current", "split": "dev", "expect": ["new"], "forbid": ["old"],
           "note_text": ""}
    assert bk._score(cur, ["D-0002", "D-0001"], "", 10, keys)["leak"] is True
    conf = dict(cur, type="conflict", expect=["a", "b"], forbid=[])
    assert bk._score(conf, ["A-0001", "A-0002"], "⚠ A-0001 contradicts A-0002", 10, keys)["warned"] is True
    ab = dict(cur, type="abstain", expect=[], forbid=[])
    assert bk._score(ab, [], "", 0, keys)["empty_ok"] is True
