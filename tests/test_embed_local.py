import hashlib

import pytest

from fieldbook_memory import embed_local as el
from fieldbook_memory import vectors
from fieldbook_memory.search import EmbedIndex


def fake_vec(text: str):
    h = hashlib.sha256(text.encode()).digest()
    v = [b / 255.0 for b in h[:16]]
    if "bracket" in text.lower():
        v[0] += 5.0                       # "semantic" axis for the tests
    return v


class Counter:
    def __init__(self):
        self.calls = 0

    def docs(self, texts):
        self.calls += len(texts)
        return [fake_vec(t) for t in texts]

    def query(self, q):
        return fake_vec(q)


def test_vector_cache_roundtrip_prune_drop(tmp_path):
    p = tmp_path / "index.sqlite"
    c = vectors.VectorCache(p)
    c.put_many("m1", {"a": [1.0, 0.0], "b": [0.0, 1.0]})
    c.put_many("m2", {"a": [0.5, 0.5]})
    assert c.count() == 3 and c.models() == {"m1": 2, "m2": 1}
    got = c.get_many("m1", ["a", "b", "z"])
    assert set(got) == {"a", "b"} and list(got["a"]) == [1.0, 0.0]
    assert c.prune("m1", {"a"}) == 1 and c.count("m1") == 1
    assert vectors.drop(p) and not p.exists() and vectors.VectorCache(p).count() == 0


def test_cosine_many():
    sims = vectors.cosine_many([1, 0], [[2, 0], [0, 3], [1, 1]])
    assert sims[0] == pytest.approx(1.0) and sims[1] == pytest.approx(0.0) and sims[2] == pytest.approx(0.7071, 1e-3)


def test_embed_index_caches_per_model(bracket):
    ent = [e for e in bracket.graph.nodes.values() if e.kind != "entity"]
    cnt = Counter()
    path = bracket.store.mem_dir / ".cache" / "index.sqlite"
    idx = EmbedIndex(path, model="local:fake", embed_docs=cnt.docs, embed_query=cnt.query)
    s1 = idx.scores("bracket fillet", ent)
    assert cnt.calls == len(ent) and len(s1) == len(ent)
    idx2 = EmbedIndex(path, model="local:fake", embed_docs=cnt.docs, embed_query=cnt.query)
    assert idx2.scores("bracket fillet", ent) == pytest.approx(s1)
    assert cnt.calls == len(ent)                          # served from the cache
    other = EmbedIndex(path, model="local:other", embed_docs=cnt.docs, embed_query=cnt.query)
    other.scores("x", ent)
    assert cnt.calls == 2 * len(ent)                      # a new model never reuses vectors


def test_provider_selection(bracket, monkeypatch):
    assert el.provider(bracket.cfg) == "auto"
    assert bracket._embed_index() is None                 # no API, no local model
    cnt = Counter()

    class FakeEmb:
        embed_docs = staticmethod(cnt.docs)
        embed_query = staticmethod(cnt.query)

    monkeypatch.setattr(el, "available", lambda name=el.DEFAULT: True)
    monkeypatch.setattr(el, "embedder", lambda name=el.DEFAULT: FakeEmb())
    idx = bracket._embed_index()
    assert idx is not None and idx.model == "local:arctic-embed-s" and idx.cosine_floor == 0.6
    pack = bracket.context_pack("bracket fillet elements")
    assert "D-0001" in pack.ids and cnt.calls > 0
    bracket.cfg.models["embed"] = {"provider": "none"}
    assert bracket._embed_index() is None


def test_model_cosine_floor_unless_explicit(bracket, monkeypatch):
    from fieldbook_memory import config
    (bracket.store.mem_dir / "project.toml").write_text("[injection]\ncosine_floor = 0.2\n", encoding="utf-8")
    assert bracket.cfg._explicit_cosine and bracket.cfg.cosine_floor == 0.2
    assert config.ProjectConfig()._explicit_cosine is False


def test_pull_verifies_checksum(tmp_path, monkeypatch):
    rev = "abc123"
    files = {"onnx/model.onnx": b"fake onnx", "tokenizer.json": b"{}"}
    src = tmp_path / "hub" / "org" / "m" / "resolve" / rev
    for rel, data in files.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_bytes(data)
    monkeypatch.setattr(el, "HF_BASE", (tmp_path / "hub").as_uri())
    monkeypatch.setenv("FIELDBOOK_MODEL_DIR", str(tmp_path / "models"))
    good = {rel: hashlib.sha256(d).hexdigest() for rel, d in files.items()}
    monkeypatch.setitem(el.MODELS, "fake", dict(el.MODELS[el.DEFAULT], repo="org/m", revision=rev, files=good))
    assert "Installed fake" in el.pull("fake", log=lambda *_: None)
    assert el.downloaded("fake")
    bad = dict(good, **{"tokenizer.json": "0" * 64})
    monkeypatch.setitem(el.MODELS, "fake2", dict(el.MODELS["fake"], files=bad))
    with pytest.raises(RuntimeError, match="checksum"):
        el.pull("fake2", log=lambda *_: None)
    assert not el.downloaded("fake2")
    assert not (el.model_dir("fake2") / "tokenizer.json").exists()


def test_status_and_doctor(bracket):
    which, detail = el.status(bracket.cfg, api_ok=False)
    assert which == "none" and ("pull" in detail or "install" in detail)
    from fieldbook_memory import ops
    text, _ = ops.doctor(bracket)
    assert "embeddings" in text


def test_forget_and_rebuild_drop_vectors(bracket):
    from fieldbook_memory import ops
    p = bracket.store.mem_dir / ".cache" / "index.sqlite"
    vectors.VectorCache(p).put_many("m", {"k": [1.0]})
    assert "index.sqlite" in ops.rebuild(bracket) and not p.exists()


def test_large_backlog_warms_in_background(bracket, monkeypatch):
    import time
    from fieldbook_memory import search
    monkeypatch.setattr(search, "INLINE_MAX", 1)
    ent = [e for e in bracket.graph.nodes.values() if e.kind != "entity"]
    cnt = Counter()
    idx = EmbedIndex(bracket.store.mem_dir / ".cache" / "index.sqlite", model="local:bg",
                     embed_docs=cnt.docs, embed_query=cnt.query)
    with pytest.raises(search.Warming):
        idx.ensure(ent, inline_max=1)
    key = (str(idx.path), idx.model)
    deadline = time.monotonic() + 10           # wait for the worker to finish, writes included
    while key in search._WARMING and time.monotonic() < deadline:
        time.sleep(0.02)
    assert key not in search._WARMING, "background warm-up did not finish"
    assert cnt.calls >= len(ent)
    assert len(idx.ensure(ent, inline_max=1)) == len(ent)       # now served from the cache
    fused, kw, em, note = search.hybrid("bracket", ent, idx)
    assert em is not None and note == ""
