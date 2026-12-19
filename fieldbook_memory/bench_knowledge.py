"""Project-knowledge benchmark: does memory put the right project knowledge in
front of the agent, and keep quiet otherwise?

    fieldbook bench knowledge [--arms bm25,...] [--split all|dev|test] [--save] [--json]

Data: bench/knowledge/projects/*.toml, one synthetic project each (FEA, a
payments service, an EEG research codebase), with hand-written notes and
questions worded differently from the notes, plus generated distractor notes
that share the project's vocabulary. Each project is built into its own vault
(cached in bench/knowledge/.vaults/).

Question types and what counts as success:
    fact, why     the note is in the pack
    current       the current note is in the pack and the superseded one is not
    history       the superseded note is in the pack
    conflict      both sides of the contradiction are in, and the pack warns
    mistake       a task with a known pitfall: the lesson/practice is in the pack
    abstain       questions from the *other* projects and off-topic requests:
                  the pack holds no entries

Questions are split into dev (80 %) and test (20 %) by a hash of their text:
tune on dev, report test.

Arms (configurations compared on the same questions):
    no-memory     nothing injected (tokens 0, recall 0): the floor
    full-vault    every accepted note injected: recall 1 at maximum token cost
    bm25          keyword search + graph expansion (embeddings off)
    others        see ARMS; added by later milestones (graph rank, embeddings)
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import random
import re
import shutil
import statistics
import time
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "bench" / "knowledge"
BUILD_VERSION = "2"
STOP = set("""a an the and or of to in on for with by at from as is are was were be been it its this that these
those we our you your i my do does did can could should would will what which who why how when where whether
not no any all each every than then there here into over under about after before again only also just so
if but use used using one two three new now""".split())

OFFTOPIC = ["write a haiku about autumn leaves", "what is the capital of Portugal?",
            "suggest a name for my new puppy", "translate thank you very much into Spanish",
            "plan a three-day trip to Kyoto", "explain how a rainbow forms",
            "give me a recipe for banana bread", "who won the 1998 football world cup?"]

# arm name → overrides (see apply_arm); "no-memory" and "full-vault" are baselines
ARMS: dict[str, dict] = {
    "bm25": {"embed": "none"},
    "ppr": {"embed": "none", "graph": "ppr"},
    "bm25+ppr": {"embed": "none", "graph": "both"},
    "local": {"embed": "local"},
    "local+ppr": {"embed": "local", "graph": "both"},
}
BASELINES = ("no-memory", "full-vault")


# ---- dataset ---------------------------------------------------------------
def load_projects(names=None) -> list[dict]:
    out = []
    for p in sorted((HERE / "projects").glob("*.toml")):
        data = tomllib.loads(p.read_text(encoding="utf-8"))
        data["_path"] = p
        data["_hash"] = hashlib.sha1((BUILD_VERSION + p.read_text(encoding="utf-8")).encode()).hexdigest()[:12]
        if not names or data["project"]["name"] in names:
            out.append(data)
    return out


def split_of(q: str) -> str:
    return "test" if int(hashlib.sha1(q.encode()).hexdigest(), 16) % 5 == 0 else "dev"


def _content_tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*", text.lower()) if t not in STOP and len(t) > 1]


def _toml_str(v) -> str:
    return json.dumps(v, ensure_ascii=False)


def build(project: dict, root: Path) -> dict:
    """Build one project's vault. Returns {key: real id}."""
    stamp = root / ".bench-build"
    keys_file = root / ".bench-keys.json"
    if stamp.exists() and stamp.read_text().strip() == project["_hash"] and keys_file.exists():
        return json.loads(keys_file.read_text(encoding="utf-8"))
    if root.exists():
        shutil.rmtree(root)
    (root / ".git").mkdir(parents=True)
    os.environ["MEMORY_GLOBAL_DIR"] = ""
    meta = project["project"]
    md = root / ".agent-memory"
    md.mkdir(parents=True)
    lines = [f"packs = {_toml_str(meta.get('packs', []))}", "", "[constants]"]
    lines += [f"{k} = {_toml_str(v)}" for k, v in (meta.get("constants") or {}).items()]
    (md / "project.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    from .core import Memory
    m = Memory(root)
    ents: dict[str, str] = {}
    for e in project.get("entity", []):
        msg = m.entity_upsert(e["type"], e["name"], e.get("aliases") or [])
        hit = m._entity_match(e["type"], e["name"], [])
        if hit is None:
            raise RuntimeError(f"{meta['name']}: entity {e['type']}:{e['name']} not created: {msg}")
        ents[f"{e['type']}:{e['name']}"] = hit.id
    keys: dict[str, str] = {}

    def ent(ref: str) -> str:
        if ref not in ents:
            raise RuntimeError(f"{meta['name']}: unknown entity {ref!r}")
        return ents[ref]

    for n in project.get("note", []):
        at = [ent(x) for x in n.get("applies_to", [])]
        sup = keys.get(n["supersedes"], "") if n.get("supersedes") else ""
        k = n["kind"]
        if k == "decision":
            msg = m.record_decision(n["title"], n["text"], rationale=n.get("why", ""), applies_to=at,
                                    supersedes=sup, force=True)
        elif k == "practice":
            msg = m.add_practice(n["title"], n["text"], n.get("why", ""), force=True, supersedes=sup)
        elif k == "assumption":
            msg = m.record_assumption(n["title"], n["text"], basis=n.get("why", ""), applies_to=at,
                                      supersedes=sup, force=True)
        elif k == "verification":
            msg = m.record_verification(n["title"], method=n.get("why", ""), conclusion=n["text"],
                                        quantities=n.get("quantities") or [], applies_to=at, supersedes=sup,
                                        force=True)
        elif k == "lesson":
            msg = m.record_lesson(n["title"], n["text"], cause=n.get("why", ""), fix=n.get("fix", ""),
                                  signatures=n.get("signatures") or [], applies_to=at, supersedes=sup, force=True)
        else:
            raise RuntimeError(f"{meta['name']}: unknown kind {k!r}")
        mm = re.match(r"Saved (\S+)", msg)
        if not mm:
            raise RuntimeError(f"{meta['name']}: note {n['key']} not saved: {msg}")
        keys[n["key"]] = mm.group(1)
    for n in project.get("note", []):
        for rel, target in n.get("links", []):
            r = m.link(keys[n["key"]], rel, keys[target])
            if not r.startswith("Linked"):
                raise RuntimeError(f"{meta['name']}: link {n['key']} {rel} {target}: {r}")
    _noise(m, project, ents, int(meta.get("noise", 0)))
    keys_file.write_text(json.dumps(keys, indent=1), encoding="utf-8")
    stamp.write_text(project["_hash"], encoding="utf-8")
    return keys


_NOISE_T = {
    "decision": [("Keep the {a} {b} for the {e}", "Keep the current {a} and {b} settings for the {e}.",
                  "Changing them was reviewed and not worth the effort."),
                 ("Document {a} in the {e} notes", "Write down how {a} relates to {b} for the {e}.",
                  "Newcomers asked about it twice."),
                 ("Defer the {a} rework on the {e}", "Postpone reworking {a} on the {e} until after {b} is settled.",
                  "Other work has priority this quarter.")],
    "practice": [("Review {a} changes with a colleague", "Any change to {a} or {b} gets a review by a colleague.",
                  "Catches mistakes early."),
                 ("Tag {a} results with the date", "Label every {a} result with the date and the {b} version.",
                  "Makes old results traceable."),
                 ("Keep {a} scripts in the repository", "Scripts that touch {a} or {b} live in the repository.",
                  "Ad-hoc copies drifted apart.")],
    "assumption": [("{A} unchanged across {b} revisions", "The {a} behaviour of the {e} is the same in every {b} revision.",
                    "No evidence of a difference so far."),
                   ("{A} effects neglected for the {e}", "Effects of {a} on {b} are neglected for the {e}.",
                    "Estimated below one percent."),
                   ("{A} taken from the reference for the {e}", "The {a} value for the {e} comes from the {b} reference.",
                    "No measurement available yet.")],
    "verification": [("Spot check of {a} on the {e}", "Spot check of {a} on the {e}: within expectations.",
                      "Single comparison against the previous {b} result."),
                     ("Regression check of {a} for the {e}", "Re-ran the {a} check for the {e}; unchanged from last month.",
                      "Same inputs as the {b} baseline."),
                     ("Sanity check of {a} totals", "Totals of {a} for the {e} add up to the {b} figures.",
                      "Hand calculation.")],
    "lesson": [("{A} warning in the {e} logs", "A {a} warning appeared in the {e} logs during the {b} run.",
                "Harmless; it disappeared after a restart."),
               ("Stale {a} cache on the {e}", "An outdated {a} cache gave old {b} numbers for the {e}.",
                "Cache not cleared after an update."),
               ("Typo in the {a} label of the {e}", "The {a} label of the {e} was misspelled in a {b} report.",
                "Copy-paste error.")],
}


def _noise(m, project: dict, ents: dict, n: int) -> None:
    """Distractor notes that reuse the project's own vocabulary and entities."""
    if n <= 0:
        return
    r = random.Random(project["project"]["name"])
    words = []
    for note in project.get("note", []):
        words += _content_tokens(note["title"] + " " + note["text"])
    vocab = sorted({w for w in words if len(w) > 3 and not w[0].isdigit()})
    names = sorted(ents)
    kinds = [k for k in ("decision", "practice", "assumption", "verification", "lesson")
             if k in m.packs.kinds]
    for i in range(n):
        k = kinds[i % len(kinds)]
        a, b = r.sample(vocab, 2)
        ref = r.choice(names)
        e_name = ref.split(":", 1)[1]
        tpl = _NOISE_T[k][(i // len(kinds)) % len(_NOISE_T[k])]
        t, body, why = (s.format(a=a, A=a.capitalize(), b=b, e=e_name) for s in tpl)
        title = f"{t} ({i})"
        at = [ents[ref]]
        if k == "decision":
            m.record_decision(title, body, rationale=why, applies_to=at, force=True)
        elif k == "practice":
            m.add_practice(title, body, why, force=True)
        elif k == "assumption":
            m.record_assumption(title, body, basis=why, applies_to=at, force=True)
        elif k == "verification":
            m.record_verification(title, method=why, conclusion=body, applies_to=at, force=True,
                                  quantities=[{"name": a, "value": round(r.uniform(1, 99), 1), "unit": "%",
                                               "criterion": "report", "passed": True}])
        else:
            m.record_lesson(title, body, cause=why, applies_to=at, force=True)


def questions(projects: list[dict]) -> dict[str, list[dict]]:
    """Per project: answerable questions from its notes, abstain questions from
    the other projects plus off-topic requests."""
    own: dict[str, list[dict]] = {}
    for p in projects:
        name = p["project"]["name"]
        partner = {}
        for n in p.get("note", []):
            for rel, t in n.get("links", []):
                if rel == "contradicts":
                    partner[n["key"]], partner[t] = t, n["key"]
        qs = []
        for n in p.get("note", []):
            for q in n.get("q", []):
                typ = q.get("type", "fact")
                exp = [n["key"]]
                forbid = []
                if typ == "conflict" and n["key"] in partner:
                    exp.append(partner[n["key"]])
                if typ == "current" and n.get("supersedes"):
                    forbid.append(n["supersedes"])
                qs.append({"project": name, "q": q["q"], "type": typ, "expect": exp, "forbid": forbid,
                           "must": q.get("must", []), "split": split_of(q["q"]),
                           "note_text": " ".join([n["title"], n["text"], n.get("why", ""), n.get("fix", "")])})
        own[name] = qs
    out = {}
    for p in projects:
        name = p["project"]["name"]
        r = random.Random("abstain-" + name)
        others = [q for k, v in own.items() if k != name for q in v]
        pick = r.sample(others, min(15 * max(1, len(projects) - 1), len(others)))
        ab = [{"project": name, "q": q["q"], "type": "abstain", "expect": [], "forbid": [], "must": [],
               "split": split_of(name + q["q"]), "note_text": "", "from": q["project"]} for q in pick]
        ab += [{"project": name, "q": q, "type": "abstain", "expect": [], "forbid": [], "must": [],
                "split": split_of(name + q), "note_text": "", "from": "off-topic"} for q in OFFTOPIC]
        out[name] = own[name] + ab
    return out


# ---- running -----------------------------------------------------------------
def apply_arm(m, overrides: dict) -> None:
    """Configure a Memory for an arm. Later milestones add keys here."""
    r = m.cfg.retrieval
    if "reranker" in overrides:
        r.reranker = overrides["reranker"]
    for k in ("graph", "max_seeds", "rel_cutoff"):
        if k in overrides:
            setattr(r, k, overrides[k])
    emb = overrides.get("embed", "none")
    if emb == "none":
        m._embed_index = lambda: None
    elif emb == "local":
        from . import embed_local
        m._embed_index = lambda: embed_local.index_for(m)
    elif emb != "config":
        raise ValueError(f"unknown embed mode {emb!r}")


def _overlap(q: str, note_text: str) -> float:
    qt = set(_content_tokens(q))
    if not qt:
        return 0.0
    nt = set(_content_tokens(note_text))
    return len(qt & nt) / len(qt)


def _full_vault_tokens(m) -> int:
    from .retrieval import describe, est_tokens
    g = m.graph
    lines = [describe(e, None, 400) for e in g.nodes.values() if e.status == "accepted"]
    return est_tokens("\n".join(lines))


def run_arm(m, keys: dict, qs: list[dict], arm: str) -> list[dict]:
    rows = []
    rev = {v: k for k, v in keys.items()}
    if arm == "no-memory":
        for q in qs:
            rows.append(_score(q, [], "", 0, keys))
        return rows
    if arm == "full-vault":
        tok = _full_vault_tokens(m)
        allk = list(keys.values())
        for q in qs:
            rows.append(_score(q, allk, "contradicts", tok, keys))
        return rows
    m.context_pack("warm up the index")
    for q in qs:
        t0 = time.perf_counter()
        pack = m.context_pack(q["q"])
        ms = (time.perf_counter() - t0) * 1000
        got = [i for i in pack.ids if i in m.graph.nodes and m.graph.nodes[i].kind != "entity"]
        row = _score(q, got, pack.text, pack.tokens, keys)
        row["ms"] = round(ms, 1)
        row["got_keys"] = [rev.get(i, i) for i in got]
        rows.append(row)
    return rows


def _score(q: dict, got: list[str], text: str, tokens: int, keys: dict) -> dict:
    exp = [keys[k] for k in q["expect"]]
    forbid = [keys[k] for k in q["forbid"]]
    hit = [i for i in exp if i in got]
    rank = next((k + 1 for k, i in enumerate(got) if i in exp), None)
    row = {"project": q["project"], "q": q["q"], "type": q["type"], "split": q["split"],
           "expect": q["expect"], "tokens": tokens, "overlap": round(_overlap(q["q"], q["note_text"]), 2)}
    if exp:
        row["recall"] = len(hit) / len(exp)
        row["precision"] = len(hit) / len(got) if got else 0.0
        row["rr"] = 1.0 / rank if rank else 0.0
        row["leak"] = any(i in got for i in forbid)
        row["warned"] = "contradicts" in text if q["type"] == "conflict" else None
    else:
        row["empty_ok"] = not got
    return row


def summarise(rows: list[dict]) -> dict:
    mean = lambda xs: round(sum(xs) / len(xs), 3) if xs else None
    ans = [r for r in rows if "recall" in r]
    ab = [r for r in rows if "empty_ok" in r]
    by = lambda t: [r for r in ans if r["type"] == t]
    cur = by("current")
    conf = by("conflict")
    lo = [r for r in ans if r["overlap"] < 0.34]
    hi = [r for r in ans if r["overlap"] >= 0.34]
    tok = [r["tokens"] for r in ans]
    lat = sorted(r["ms"] for r in rows if "ms" in r)
    return {
        "questions": len(rows), "answerable": len(ans), "abstain": len(ab),
        "recall": mean([r["recall"] for r in ans]), "precision": mean([r["precision"] for r in ans]),
        "mrr": mean([r["rr"] for r in ans]),
        "abstain_correct": mean([1.0 if r["empty_ok"] else 0.0 for r in ab]),
        "mistake_avoided": mean([r["recall"] for r in by("mistake")]),
        "current_ok": mean([1.0 if (r["recall"] == 1 and not r["leak"]) else 0.0 for r in cur]),
        "stale_leak": mean([1.0 if r["leak"] else 0.0 for r in cur]),
        "conflict_warned": mean([1.0 if (r["recall"] == 1 and r["warned"]) else 0.0 for r in conf]),
        "recall_low_overlap": mean([r["recall"] for r in lo]), "n_low_overlap": len(lo),
        "recall_high_overlap": mean([r["recall"] for r in hi]),
        "tokens_mean": round(statistics.mean(tok)) if tok else 0,
        "latency_p50_ms": round(statistics.median(lat), 1) if lat else None,
        "by_type": {t: {"n": len(by(t)), "recall": mean([r["recall"] for r in by(t)])}
                    for t in ("fact", "why", "current", "history", "conflict", "mistake") if by(t)},
    }


def run(arms: list[str], split: str = "all", project_names=None, vault_dir: Path | None = None) -> dict:
    projects = load_projects(project_names)
    if not projects:
        raise RuntimeError("no benchmark projects found")
    allq = questions(load_projects()) if project_names else questions(projects)
    vault_dir = vault_dir or HERE / ".vaults"
    results: dict[str, list[dict]] = {a: [] for a in arms}
    from .core import Memory
    for p in projects:
        name = p["project"]["name"]
        root = vault_dir / name
        keys = build(p, root)
        qs = [q for q in allq[name] if split == "all" or q["split"] == split]
        for arm in arms:
            m = Memory(root)
            if arm not in BASELINES:
                if arm not in ARMS:
                    raise ValueError(f"unknown arm {arm!r}; known: {', '.join(list(BASELINES) + list(ARMS))}")
                apply_arm(m, ARMS[arm])
            results[arm] += run_arm(m, keys, qs, arm)
    return {"when": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "split": split,
            "projects": [p["project"]["name"] for p in projects],
            "notes": {p["project"]["name"]: len(p.get("note", [])) + int(p["project"].get("noise", 0))
                      for p in projects},
            "arms": {a: summarise(rows) for a, rows in results.items()}, "rows": results}


def render(res: dict, misses_for: str | None = None) -> str:
    f = lambda v: "–" if v is None else (f"{v:.2f}" if isinstance(v, float) else str(v))
    arms = res["arms"]
    first = next(iter(arms.values()))
    out = [f"### Knowledge benchmark — {res['when'][:10]} · split `{res['split']}`", "",
           f"{sum(res['notes'].values())} notes in {len(res['projects'])} projects · {first['answerable']} "
           f"answerable questions ({first['n_low_overlap']} worded mostly differently from the note) · "
           f"{first['abstain']} abstain", "",
           "| arm | recall | precision | MRR | abstain | mistake avoided | current ok | stale leak "
           "| conflict warned | recall (low overlap) | tokens/pack | p50 ms |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for a, s in arms.items():
        out.append(f"| {a} | {f(s['recall'])} | {f(s['precision'])} | {f(s['mrr'])} | {f(s['abstain_correct'])} "
                   f"| {f(s['mistake_avoided'])} | {f(s['current_ok'])} | {f(s['stale_leak'])} "
                   f"| {f(s['conflict_warned'])} | {f(s['recall_low_overlap'])} | {s['tokens_mean']} "
                   f"| {f(s['latency_p50_ms'])} |")
    out.append("")
    real = [a for a in arms if a not in BASELINES]
    if real:
        a = misses_for or real[-1]
        bt = arms[a]["by_type"]
        out += [f"Recall by question type ({a}): " + ", ".join(f"{t} {f(v['recall'])} (n={v['n']})"
                                                               for t, v in bt.items()), ""]
        bad = [r for r in res["rows"][a] if r.get("recall", 1) < 1 or r.get("empty_ok") is False]
        if bad:
            out += [f"<details><summary>misses ({a}, {len(bad)})</summary>", ""]
            for r in bad[:80]:
                want = r["expect"] or "∅"
                out.append(f"- [{r['project']}/{r['type']}] `{r['q']}` expected {want} got {r.get('got_keys') or '∅'}")
            out += ["", "</details>", ""]
    return "\n".join(out)


def save(res: dict, label: str = "") -> None:
    row = {"when": res["when"], "split": res["split"], "label": label,
           "arms": {a: {k: v for k, v in s.items() if k != "by_type"} for a, s in res["arms"].items()}}
    with open(HERE / "history.jsonl", "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(row) + "\n")
    with open(HERE / "RESULTS.md", "a", encoding="utf-8", newline="\n") as fh:
        fh.write("\n" + render(res) + "\n")
