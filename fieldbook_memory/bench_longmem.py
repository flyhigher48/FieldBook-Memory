"""Chat-memory benchmarks: LongMemEval and LoCoMo (see docs/longmem-plan.md).

    fieldbook bench longmem fetch [--dataset NAME]
    fieldbook bench longmem run --dataset longmemeval-s|longmemeval-oracle|locomo
                                [--mode turns|journal] [--arms bm25,local,...] [--sample N]
                                [--qa] [--qa-arms no-memory,bm25,...] [--max-calls N] [--save]

What it does:
    1. fetch   downloads a dataset into ~/.cache/fieldbook/bench/ (FIELDBOOK_BENCH_DIR) and checks
               its pinned SHA-256. Nothing is written into the repository. LoCoMo is CC BY-NC 4.0:
               non-commercial use only, never redistributed.
    2. build   turns the chat history into a vault. One vault per LongMemEval question (each has
               its own history) and one per LoCoMo conversation. Cached by content hash.
                 turns    one note per user+assistant exchange (LongMemEval) or per turn (LoCoMo)
                 journal  one session journal per session, built the way the observer builds one
                          without an LLM (first line of each user message)
    3. retrieve  context_pack(question) with a fixed budget, the clock set to the question's date.
               Deterministic: no LLM. Scores whether the evidence sessions/turns are in the pack.
    4. qa      (optional, --qa) an answering model gets the selected notes in full and the
               question; a judge model grades the answer. LongMemEval uses the official judge
               prompts (MIT, xiaowu0162/LongMemEval src/evaluation/evaluate_qa.py); LoCoMo uses
               token F1 as in the paper plus the same yes/no judge.

Privacy: only dataset text and fixed prompts are sent. Requests go through urllib with three
headers (no SDK telemetry headers), and every request body is checked against the local user
name, host name, home directory and git identity before it leaves; a match blocks the call.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import getpass
import hashlib
import json
import math
import os
import random
import re
import threading
import shutil
import socket
import statistics
import string
import subprocess
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

BUILD_VERSION = "1"
HERE = Path(__file__).resolve().parent.parent / "bench" / "longmem"

_HF = "https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/98d7416c24c778c2fee6e6f3006e7a073259d48f/"
DATASETS = {
    "longmemeval-s": {
        "file": "longmemeval/longmemeval_s_cleaned.json", "url": _HF + "longmemeval_s_cleaned.json",
        "sha256": "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442",
        "license": "MIT (xiaowu0162/longmemeval-cleaned)", "mb": 277},
    "longmemeval-oracle": {
        "file": "longmemeval/longmemeval_oracle.json", "url": _HF + "longmemeval_oracle.json",
        "sha256": "821a2034d219ab45846873dd14c14f12cfe7776e73527a483f9dac095d38620c",
        "license": "MIT (xiaowu0162/longmemeval-cleaned)", "mb": 15},
    "locomo": {
        "file": "locomo/locomo10.json",
        "url": "https://raw.githubusercontent.com/snap-research/locomo/"
               "3eb6f2c585f5e1699204e3c3bdf7adc5c28cb376/data/locomo10.json",
        "sha256": "79fa87e90f04081343b8c8debecb80a9a6842b76a7aa537dc9fdf651ea698ff4",
        "license": "CC BY-NC 4.0 (snap-research/locomo): non-commercial use only; do not redistribute",
        "mb": 3},
}
# The LoCoMo README does not name its numeric categories; this is the mapping later work uses
# (it matches the per-category counts 282/321/96/841/446).
LOCOMO_CATEGORY = {1: "multi-hop", 2: "temporal", 3: "open-domain", 4: "single-hop", 5: "adversarial"}

ARMS = {"bm25": {"embed": "none"}, "ppr": {"embed": "none", "graph": "ppr"},
        "bm25+ppr": {"embed": "none", "graph": "both"},
        "bm25+dec": {"embed": "none", "decompose": True}, "local+dec": {"embed": "local", "decompose": True},
        "local": {"embed": "local"}, "local+ppr": {"embed": "local", "graph": "both"}}
QA_BASELINES = ("no-memory", "full-history")
# No endpoint, model or key is built in. QA uses any OpenAI-compatible chat endpoint (a local
# llama.cpp / vLLM / Ollama server, or a hosted one), configured per run:
#   --base-url / FIELDBOOK_BENCH_BASE_URL   (else MEMORY_LLM_BASE_URL, the observer's endpoint)
#   --model    / FIELDBOOK_BENCH_MODEL      (else MEMORY_LLM_MODEL)
#   key          FIELDBOOK_BENCH_API_KEY    (else MEMORY_LLM_API_KEY; optional for local servers)
#   extra JSON   FIELDBOOK_BENCH_EXTRA_BODY (merged into every request, e.g. provider options)


def cache_root() -> Path:
    return Path(os.environ.get("FIELDBOOK_BENCH_DIR") or Path.home() / ".cache" / "fieldbook" / "bench")


# ---- L0: fetch -----------------------------------------------------------------
def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def path_of(name: str) -> Path:
    if name not in DATASETS:
        raise ValueError(f"unknown dataset {name!r}; known: {', '.join(DATASETS)}")
    return cache_root() / DATASETS[name]["file"]


def fetch(name: str, log=print) -> Path:
    d = DATASETS[name]
    p = path_of(name)
    if p.exists() and _sha256(p) == d["sha256"]:
        log(f"{name}: already downloaded ({p}). License: {d['license']}")
        return p
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".part")
    log(f"{name}: downloading about {d['mb']} MB. License: {d['license']}")
    req = urllib.request.Request(d["url"], headers={"User-Agent": "fieldbook-bench"})
    with urllib.request.urlopen(req, timeout=120) as r, tmp.open("wb") as fh:
        shutil.copyfileobj(r, fh, 1 << 20)
    got = _sha256(tmp)
    if got != d["sha256"]:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"{name}: SHA-256 mismatch ({got}); not using the file")
    tmp.replace(p)
    log(f"{name}: saved to {p}")
    return p


# ---- loaders: both datasets → problems ------------------------------------------
# problem = {"id", "dataset", "speakers": [..], "sessions": [{"sid", "date", "turns": [{"tid", "role",
#            "text", "evid"}]}], "questions": [{"qid", "q", "answer", "type", "date", "evid_sessions",
#            "evid_turns", "abstain"}]}
_LME_DATE = re.compile(r"(\d{4})/(\d{1,2})/(\d{1,2})")
_MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                       "september", "october", "november", "december"], 1)}


def _lme_date(s: str) -> str:
    m = _LME_DATE.search(s or "")
    return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat() if m else ""


def _locomo_date(s: str) -> str:
    m = re.search(r"(\d{1,2})\s+([A-Za-z]+),?\s+(\d{4})", s or "")
    if not m or m.group(2).lower() not in _MONTHS:
        return ""
    return dt.date(int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1))).isoformat()


def load_longmemeval(data: list[dict], dataset: str = "longmemeval") -> list[dict]:
    out = []
    for x in data:
        sessions = []
        for sid, date, turns in zip(x["haystack_session_ids"], x["haystack_dates"], x["haystack_sessions"]):
            sessions.append({"sid": sid, "date": _lme_date(date), "turns": [
                {"tid": f"{sid}#{i}", "role": t.get("role", ""), "text": t.get("content") or "",
                 "evid": bool(t.get("has_answer"))} for i, t in enumerate(turns)]})
        abstain = x["question_id"].endswith("_abs")
        have = {s["sid"] for s in sessions}
        q = {"qid": x["question_id"], "q": x["question"], "answer": str(x["answer"]),
             "type": x["question_type"] + ("/abs" if abstain else ""), "date": _lme_date(x["question_date"]),
             "evid_sessions": [] if abstain else [s for s in x["answer_session_ids"] if s in have],
             "evid_turns": [] if abstain else [t["tid"] for s in sessions for t in s["turns"] if t["evid"]],
             "abstain": abstain}
        out.append({"id": x["question_id"], "dataset": dataset, "speakers": ["user", "assistant"],
                    "sessions": sessions, "questions": [q]})
    return out


_DIA = re.compile(r"D(\d+):(\d+)")


def load_locomo(data: list[dict]) -> list[dict]:
    out = []
    for x in data:
        c = x["conversation"]
        nums = sorted(int(k.split("_")[1]) for k in c if re.fullmatch(r"session_\d+", k))
        sessions = []
        for n in nums:
            turns = []
            for t in c[f"session_{n}"]:
                text = t.get("text") or ""
                if t.get("blip_caption"):
                    text += f" [shares a photo: {t['blip_caption']}]"
                turns.append({"tid": t["dia_id"], "role": t.get("speaker", ""), "text": text, "evid": False})
            sessions.append({"sid": f"D{n}", "date": _locomo_date(c.get(f"session_{n}_date_time", "")),
                             "turns": turns})
        last = max((s["date"] for s in sessions if s["date"]), default="")
        have = {t["tid"] for s in sessions for t in s["turns"]}
        qs = []
        for i, q in enumerate(x["qa"]):
            cat = int(q["category"])
            ev = [f"D{a}:{b}" for a, b in _DIA.findall(str(q.get("evidence", "")))]
            ev = [e for e in dict.fromkeys(ev) if e in have]
            adv = cat == 5
            qs.append({"qid": f"{x['sample_id']}:{i}", "q": q["question"],
                       "answer": "Not mentioned in the conversation." if adv else str(q.get("answer", "")),
                       "type": LOCOMO_CATEGORY.get(cat, str(cat)), "date": last,
                       "evid_sessions": [] if adv else list(dict.fromkeys(e.split(":")[0] for e in ev)),
                       "evid_turns": [] if adv else ev, "abstain": adv})
        out.append({"id": x["sample_id"], "dataset": "locomo", "speakers": [c.get("speaker_a", ""),
                    c.get("speaker_b", "")], "sessions": sessions, "questions": qs})
    return out


def load(name: str) -> list[dict]:
    p = path_of(name)
    if not p.exists():
        raise FileNotFoundError(f"{name} is not downloaded; run: fieldbook bench longmem fetch --dataset {name}")
    data = json.loads(p.read_text(encoding="utf-8"))
    return load_locomo(data) if name == "locomo" else load_longmemeval(data, name)


def sample(problems: list[dict], n: int, seed: int = 7) -> list[tuple[dict, dict]]:
    """Stratified by question type, deterministic. n <= 0: every question."""
    pairs = [(p, q) for p in problems for q in p["questions"]]
    if n <= 0 or n >= len(pairs):
        return pairs
    by = defaultdict(list)
    for pq in pairs:
        by[pq[1]["type"]].append(pq)
    rng = random.Random(seed)
    for v in by.values():
        v.sort(key=lambda pq: pq[1]["qid"])
        rng.shuffle(v)
    out, types = [], sorted(by)
    while len(out) < n:
        for t in types:
            if by[t] and len(out) < n:
                out.append(by[t].pop())
    return out


# ---- build: chat → vault -----------------------------------------------------------
def _units(p: dict, mode: str) -> list[dict]:
    """[{"sid", "date", "tids", "title", "text", "kind"}] — one per note."""
    out = []
    for s in p["sessions"]:
        if mode == "journal":
            users = [t for t in s["turns"] if t["role"] != "assistant"]
            lines = [(t["role"] + ": " if p["dataset"] == "locomo" else "Asked: ") +
                     (t["text"].strip().splitlines() or [""])[0][:160] for t in users]
            goal = re.split(r"(?<=[.!?])\s", lines[0].split(": ", 1)[-1], maxsplit=1)[0][:200] if lines else ""
            out.append({"sid": s["sid"], "date": s["date"], "tids": [t["tid"] for t in users],
                        "title": f"Session {s['date']} {s['sid']}", "kind": "journal",
                        "text": "\n".join(f"{t['role']}: {t['text']}" for t in s["turns"]),
                        "body": f"## Goal\n\n{goal}\n\n## Work done\n\n" + "\n".join(f"- {x}" for x in lines)})
            continue
        turns = s["turns"]
        i = 0
        while i < len(turns):
            grp = [turns[i]]
            if p["dataset"] != "locomo" and turns[i]["role"] == "user" and i + 1 < len(turns) \
                    and turns[i + 1]["role"] == "assistant":
                grp.append(turns[i + 1])
            i += len(grp)
            text = "\n\n".join(f"{t['role']}: {t['text'].strip()}" for t in grp)
            first = " ".join(grp[0]["text"].split())[:90]
            out.append({"sid": s["sid"], "date": s["date"], "tids": [t["tid"] for t in grp],
                        "title": f"{grp[0]['role']}: {first}", "kind": "decision", "text": text,
                        "body": f"## Context\n\nConversation session {s['sid']}, {s['date']}.\n\n## Decision\n\n{text}"})
    return out


_CAP = re.compile(r"(?<![.!?]\s)(?<!^)\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\b", re.M)
_NOT_NAMES = set("""I I'm I've I'd I'll Hi Hey Hello Thanks Thank Yes No Sure Okay Ok Oh Wow Great Good Also However
Here There This That These Those What When Where Which Who Why How It It's If In On At For And But Or So
Monday Tuesday Wednesday Thursday Friday Saturday Sunday January February March April May June July August
September October November December Mr Mrs Ms Dr The A An My Your Our Their His Her We You They He She
Let Let's Please Just Maybe Well Of To As By With From Do Does Did Can Could Would Should Will Is Are Was
Were Be Been Being Have Has Had Not All Some Any Each Every Both Either Neither One Two Three First Second
Additionally Overall Finally Remember Note Consider Try Use Make Keep Start Check Look Some Many Most""".split())
LINK_MODES = ("none", "session", "entities", "both")
ENTITY_MAX_SHARE = 0.03          # a name in more than 3 % of notes is a hub (a speaker, "AI"): not linked


def _names(text: str) -> set[str]:
    out = set()
    for m in _CAP.finditer(text):
        name = m.group(1)
        words = name.split()
        while words and words[0] in _NOT_NAMES:
            words = words[1:]
        if words and len(" ".join(words)) >= 3 and words[-1] not in _NOT_NAMES:
            out.add(" ".join(words))
    return out


def _links(units: list[dict], ids: list[str], links: str) -> tuple[dict[int, list[dict]], dict[str, str]]:
    """({unit index: [link]}, {entity id: name}). session: each note links to the next one in its
    session. entities: names that recur across sessions become topic entities the notes apply to."""
    from .store import entity_id
    out: dict[int, list[dict]] = defaultdict(list)
    ents: dict[str, str] = {}
    if links in ("session", "both"):
        for i in range(len(units) - 1):
            if units[i]["sid"] == units[i + 1]["sid"]:
                out[i].append({"rel": "related", "to": ids[i + 1]})
    if links in ("entities", "both"):
        found = [_names(u["text"]) for u in units]
        df = Counter(n for f in found for n in f)
        sessions: dict[str, set] = defaultdict(set)
        for u, f in zip(units, found):
            for n in f:
                sessions[n].add(u["sid"])
        cap = max(3, int(ENTITY_MAX_SHARE * len(units)))
        keep = {n for n, c in df.items() if 2 <= c <= cap and len(sessions[n]) >= 2}
        for i, f in enumerate(found):
            for n in sorted(f & keep):
                eid = entity_id("topic", n)
                ents[eid] = n
                out[i].append({"rel": "applies_to", "to": eid})
    return out, ents


def _problem_hash(p: dict, mode: str, links: str = "none") -> str:
    h = hashlib.sha1(f"{BUILD_VERSION}|{mode}|{links}|{p['id']}".encode())
    for s in p["sessions"]:
        h.update(s["sid"].encode())
        h.update(str(len(s["turns"])).encode())
    return h.hexdigest()[:12]


def build(p: dict, mode: str, root: Path, links: str = "none") -> dict:
    """Write the vault for one problem. Returns {entry id: {"sid", "date", "tids", "text"}}."""
    from .store import SCHEMA, Entry
    if links not in LINK_MODES:
        raise ValueError(f"unknown links {links!r}; known: {', '.join(LINK_MODES)}")
    stamp, mapf = root / ".bench-build", root / ".bench-map.json"
    want = _problem_hash(p, mode, links)
    if stamp.exists() and stamp.read_text().strip() == want and mapf.exists():
        return json.loads(mapf.read_text(encoding="utf-8"))
    if root.exists():
        shutil.rmtree(root)
    (root / ".git").mkdir(parents=True)
    mem = root / ".agent-memory"
    mem.mkdir()
    (mem / "project.toml").write_text("", encoding="utf-8")
    mapping = {}
    units = _units(p, mode)
    ids = [f"{'J' if u['kind'] == 'journal' else 'D'}-{n:05d}" for n, u in enumerate(units, 1)]
    link_map, ents = _links(units, ids, links)
    if ents:
        d = mem / "entities" / "topic"
        d.mkdir(parents=True)
        for eid, name in ents.items():
            e = Entry(id=eid, kind="entity", title=name, created="2000-01-01T00:00:00Z",
                      updated="2000-01-01T00:00:00Z", entity_type="topic", schema=SCHEMA,
                      body=f"## Description\n\nMentioned in the conversation: {name}.")
            (d / f"{eid}.md").write_text(e.to_markdown(), encoding="utf-8", newline="\n")
    for n, u in enumerate(units, 1):
        folder = "journal" if u["kind"] == "journal" else "decisions"
        eid = ids[n - 1]
        ts = (u["date"] or "2000-01-01") + "T12:00:00Z"
        e = Entry(id=eid, kind=u["kind"], title=u["title"], created=ts, updated=ts,
                  valid_from=u["date"] or "", body=u["body"], schema=SCHEMA,
                  tags=["journal"] if u["kind"] == "journal" else [],
                  exportable=u["kind"] != "journal", links=link_map.get(n - 1, []))
        d = mem / folder
        d.mkdir(exist_ok=True)
        (d / f"{eid}.md").write_text(e.to_markdown(), encoding="utf-8", newline="\n")
        mapping[eid] = {"sid": u["sid"], "date": u["date"], "tids": u["tids"], "text": u["text"]}
    mapf.write_text(json.dumps(mapping), encoding="utf-8")
    stamp.write_text(want, encoding="utf-8")
    return mapping


def build_facts(p: dict, root: Path, llm, model_tag: str) -> dict:
    """Vault of observer facts: each session goes through observer.facts.extract + save (superseding
    included), in date order. Returns {fact id: {"sid", "date", "tids", "text"}}."""
    from .core import Memory
    from .observer import facts as _facts
    from .observer.preprocess import Batch, Msg
    stamp, mapf = root / ".bench-build", root / ".bench-map.json"
    want = _problem_hash(p, "facts", model_tag)
    if stamp.exists() and stamp.read_text().strip() == want and mapf.exists():
        return json.loads(mapf.read_text(encoding="utf-8"))
    if root.exists():
        shutil.rmtree(root)
    (root / ".git").mkdir(parents=True)
    (root / ".agent-memory").mkdir()
    (root / ".agent-memory" / "project.toml").write_text("", encoding="utf-8")
    m = Memory(root)
    mapping: dict = {}
    chat = p["dataset"] == "locomo"
    for s in sorted(p["sessions"], key=lambda s: s["date"] or ""):
        msgs, refs = [], {}
        for i, t in enumerate(s["turns"], 1):
            sp = "user" if chat or t["role"] == "user" else "assistant"
            text = f"{t['role']}: {t['text']}" if chat else t["text"]
            msgs.append(Msg(ref=f"m{i}", seq=i, mid=t["tid"], speaker=sp, text=text))
            refs[f"m{i}"] = t["tid"]
        found, _info = _facts.extract(llm, Batch(msgs=msgs), s["date"])
        ids = _facts.save(m, found, s["sid"], s["date"], model_tag)
        by_text = {f["fact"]: f for f in found}
        for eid in ids:
            f = by_text.get(m.store.get(eid).section("Fact").strip())
            if f is None:
                continue
            mapping[eid] = {"sid": s["sid"], "date": s["date"], "tids": [refs[f["msg"]]],
                            "text": f"{f['fact']} (\"{f['quote']}\")"}
    mapf.write_text(json.dumps(mapping), encoding="utf-8")
    stamp.write_text(want, encoding="utf-8")
    return mapping


# ---- the clock: "today" is the question's date ---------------------------------------
@contextlib.contextmanager
def clock(date: str):
    """Make relative dates, recency and journal decay count from `date`, not from today."""
    from . import retrieval, temporal
    if not date:
        yield
        return
    now = dt.datetime.fromisoformat(date + "T23:59:59+00:00")
    orig = (temporal.parse_when, retrieval._recency, retrieval.journal_weight)
    base_parse = orig[0]

    def age(e) -> int:
        try:
            return max((now - dt.datetime.fromisoformat((e.updated or e.created).replace("Z", "+00:00"))).days, 0)
        except (TypeError, ValueError):
            return 0

    temporal.parse_when = lambda text, now_=None: base_parse(text, now_ or now.date())
    retrieval._recency = lambda e: 0.85 + 0.15 * 0.5 ** (age(e) / retrieval.RECENCY_HALF_LIFE_DAYS)
    retrieval.journal_weight = lambda e: retrieval.JOURNAL_WEIGHT * 0.5 ** (age(e) / retrieval.JOURNAL_HALF_LIFE_DAYS)
    try:
        yield
    finally:
        temporal.parse_when, retrieval._recency, retrieval.journal_weight = orig


# ---- L1/L2: retrieval ------------------------------------------------------------------
def _ndcg(ranked: list[str], rel: set, k: int) -> float:
    dcg = sum(1 / math.log2(i + 2) for i, s in enumerate(ranked[:k]) if s in rel)
    ideal = sum(1 / math.log2(i + 2) for i in range(min(len(rel), k)))
    return dcg / ideal if ideal else 0.0


def score_retrieval(q: dict, got: list[str], mapping: dict, tokens: int) -> dict:
    sessions = list(dict.fromkeys(mapping[i]["sid"] for i in got))
    covered = {t for i in got for t in mapping[i]["tids"]}
    row = {"qid": q["qid"], "type": q["type"], "tokens": tokens, "n": len(got)}
    if q["abstain"]:
        row["empty_ok"] = not got
        return row
    ev = set(q["evid_sessions"])
    if not ev:
        return row
    row.update({
        "sess_any": float(bool(ev & set(sessions))), "sess_all": float(ev <= set(sessions)),
        "any@5": float(bool(ev & set(sessions[:5]))), "all@5": float(ev <= set(sessions[:5])),
        "any@10": float(bool(ev & set(sessions[:10]))), "ndcg@10": round(_ndcg(sessions, ev, 10), 4)})
    if q["evid_turns"]:
        row["turn_recall"] = len(covered & set(q["evid_turns"])) / len(q["evid_turns"])
    return row


def history_tokens(p: dict) -> int:
    return sum((len(t["text"]) + 3) // 4 for s in p["sessions"] for t in s["turns"])


class PlanAdapter:
    """Lets the core's planner call the benchmark's chat client (cached, budgeted, privacy-checked)."""
    can_chat = True
    decompose_timeout = 180.0             # free models queue and rate-limit; the bench can wait

    def __init__(self, client: "ChatClient"):
        self.client, self.calls, self.failed = client, 0, 0

    def chat_json(self, system: str, user: str, max_tokens: int | None = None) -> dict:
        from .llm import extract_json
        self.calls += 1
        try:
            return extract_json(self.client.chat(system, user, max_tokens=max(int(max_tokens or 300), 600)))
        except Exception:
            self.failed += 1
            raise


def apply_arm(m, arm: str, retrieval: dict | None = None, planner_llm: "PlanAdapter | None" = None) -> None:
    from . import bench_knowledge, embed_local
    if arm not in ARMS:
        raise ValueError(f"unknown arm {arm!r}; known: {', '.join(ARMS)}")
    spec = {**ARMS[arm], **(retrieval or {})}
    bench_knowledge.apply_arm(m, {k: v for k, v in spec.items() if k != "decompose"})
    if spec.get("decompose"):
        if planner_llm is None:
            raise RuntimeError(f"arm {arm} needs a planner model")
        m.cfg.retrieval.decompose = True
        m.cfg.retrieval.decompose_timeout_s = getattr(planner_llm, "decompose_timeout", 180.0)
        m.__dict__.setdefault("_task_llms", {})["plan"] = planner_llm
    if ARMS[arm].get("embed") == "local":
        if m._embed_index() is None:
            raise RuntimeError("local embeddings unavailable: run `fieldbook models pull embed` "
                               "and install the onnx extra")
        embed_local.warm(m, log=lambda *_: None)


# ---- L3: QA through an OpenAI-compatible endpoint ---------------------------------------
class BudgetExhausted(RuntimeError):
    pass


class Blocked(RuntimeError):
    pass


def deny_list() -> list[str]:
    """Strings that identify this machine or person. A request containing one is never sent."""
    out = {str(Path.home()), getpass.getuser(), socket.gethostname()}
    for key in ("user.email", "user.name"):
        try:
            v = subprocess.run(["git", "config", "--global", key], capture_output=True, text=True,
                               timeout=5).stdout.strip()
            out.add(v)
        except (OSError, subprocess.SubprocessError):
            pass
    out |= {x.strip() for x in os.environ.get("FIELDBOOK_PRIVACY_DENY", "").split(",")}
    return sorted(x for x in out if len(x) >= 4 and x.lower() not in ("root", "user", "localhost"))


def endpoint(base_url: str = "", model: str = "") -> tuple[str, str, str]:
    """(base URL, model, key) from the arguments, then FIELDBOOK_BENCH_*, then MEMORY_LLM_*."""
    env = os.environ.get
    base = (base_url or env("FIELDBOOK_BENCH_BASE_URL") or env("MEMORY_LLM_BASE_URL") or "").strip()
    mdl = (model or env("FIELDBOOK_BENCH_MODEL") or env("MEMORY_LLM_MODEL") or "").strip()
    key = (env("FIELDBOOK_BENCH_API_KEY") or env("MEMORY_LLM_API_KEY") or "").strip()
    return base, mdl, key


def _scrub(text: str) -> str:
    """Drop account identifiers that some providers echo in error bodies."""
    return re.sub(r'"?user_id"?\s*:\s*"[^"]*"', '"user_id":"…"', text)


class ChatClient:
    """Minimal OpenAI-compatible chat client: urllib, at most three headers, a disk cache, a call budget
    and a privacy check. Works against a local server with no key."""

    def __init__(self, model: str = "", key: str | None = None, max_calls: int = 50, min_interval: float = 0.0,
                 transport=None, cache_dir: Path | None = None, base_url: str = ""):
        b, m, k = endpoint(base_url, model)
        self.base_url, self.model, self.key = b.rstrip("/"), m, k if key is None else key
        self.max_calls, self.min_interval = max_calls, min_interval
        try:
            self.extra = json.loads(os.environ.get("FIELDBOOK_BENCH_EXTRA_BODY") or "{}")
        except ValueError:
            raise ValueError("FIELDBOOK_BENCH_EXTRA_BODY is not valid JSON") from None
        import threading
        self._lock = threading.Lock()
        self.calls = self.cached = self.blocked = 0
        self._last = 0.0
        self.deny = [d.lower() for d in deny_list()]
        self.cache = cache_dir or cache_root() / "llm-cache"
        self.transport = transport or self._post

    def _post(self, body: bytes) -> dict:
        headers = {"Content-Type": "application/json", "User-Agent": "fieldbook-bench"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        req = urllib.request.Request(self.base_url + "/chat/completions", data=body, method="POST", headers=headers)
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read().decode("utf-8"))

    def chat(self, system: str, user: str, max_tokens: int = 1024) -> str:
        text = self._chat(system, user, max_tokens)
        if not text:                      # a reasoning model can spend the whole allowance thinking
            text = self._chat(system, user, max_tokens * 3)
        return text

    def _chat(self, system: str, user: str, max_tokens: int) -> str:
        payload = {"model": self.model, "temperature": 0, "max_tokens": max_tokens, **self.extra,
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        low = body.decode("utf-8").lower()
        hit = next((d for d in self.deny if d in low), None)
        if hit is not None:
            with self._lock:
                self.blocked += 1
            raise Blocked("request contains local identifying text; not sent")
        key = hashlib.sha256(body).hexdigest()
        cf = self.cache / f"{key}.json"
        hit_text = _read_cache(cf)
        if hit_text is not None:
            with self._lock:
                self.cached += 1
            return hit_text
        if self.transport == self._post and not (self.base_url and self.model):
            raise BudgetExhausted("no endpoint: pass --base-url and --model (or set FIELDBOOK_BENCH_BASE_URL and "
                                  "FIELDBOOK_BENCH_MODEL, or the observer's MEMORY_LLM_*)")
        for attempt in range(4):
            with self._lock:
                if self.calls >= self.max_calls:
                    raise BudgetExhausted(f"call budget of {self.max_calls} used")
                wait = self.min_interval - (time.monotonic() - self._last)
                if wait > 0 and self.transport == self._post:
                    time.sleep(wait)
                self._last = time.monotonic()
                self.calls += 1
            try:
                data = self.transport(body)
                break
            except urllib.error.HTTPError as exc:
                detail = _scrub(exc.read().decode("utf-8", "replace"))[:300]
                if exc.code == 429 and "per-day" not in detail and attempt < 3:
                    time.sleep(float(exc.headers.get("Retry-After") or 15 * (attempt + 1)))
                    continue
                if exc.code == 429:
                    raise BudgetExhausted(f"rate limit: {detail}") from None
                raise RuntimeError(f"HTTP {exc.code}: {detail}") from None
        if "error" in data:
            raise RuntimeError(f"endpoint error: {_scrub(json.dumps(data['error']))[:300]}")
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        from .llm import strip_think
        text = strip_think(msg.get("content") or "").strip()
        if text:                          # never cache an empty reply
            self.cache.mkdir(parents=True, exist_ok=True)
            # write then rename: a parallel worker never sees a half-written file
            tmp = cf.with_name(f"{cf.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps({"model": self.model, "text": text}), encoding="utf-8")
            os.replace(tmp, cf)
        return text


def _read_cache(cf: Path) -> str | None:
    """A cached reply, or None if there is none or the file is unreadable."""
    try:
        text = json.loads(cf.read_text(encoding="utf-8"))["text"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return text if isinstance(text, str) and text else None


# Official LongMemEval judge prompts (MIT, xiaowu0162/LongMemEval src/evaluation/evaluate_qa.py).
_J_BASE = ("I will give you a question, a correct answer, and a response from a model. Please answer yes if the "
           "response contains the correct answer. Otherwise, answer no. If the response is equivalent to the correct "
           "answer or contains all the intermediate steps to get the correct answer, you should also answer yes. If "
           "the response only contains a subset of the information required by the answer, answer no. ")
_J_TAIL = "\n\nQuestion: {}\n\nCorrect Answer: {}\n\nModel Response: {}\n\nIs the model response correct? Answer yes or no only."
JUDGE = {
    "default": _J_BASE + _J_TAIL,
    "temporal-reasoning": _J_BASE + (
        "In addition, do not penalize off-by-one errors for the number of days. If the question asks for the number "
        "of days/weeks/months, etc., and the model makes off-by-one errors (e.g., predicting 19 days when the answer "
        "is 18), the model's response is still correct. ") + _J_TAIL,
    "knowledge-update": (
        "I will give you a question, a correct answer, and a response from a model. Please answer yes if the response "
        "contains the correct answer. Otherwise, answer no. If the response contains some previous information along "
        "with an updated answer, the response should be considered as correct as long as the updated answer is the "
        "required answer.") + _J_TAIL,
    "single-session-preference": (
        "I will give you a question, a rubric for desired personalized response, and a response from a model. Please "
        "answer yes if the response satisfies the desired response. Otherwise, answer no. The model does not need to "
        "reflect all the points in the rubric. The response is correct as long as it recalls and utilizes the user's "
        "personal information correctly.\n\nQuestion: {}\n\nRubric: {}\n\nModel Response: {}\n\nIs the model response "
        "correct? Answer yes or no only."),
    "abstain": (
        "I will give you an unanswerable question, an explanation, and a response from a model. Please answer yes if "
        "the model correctly identifies the question as unanswerable. The model could say that the information is "
        "incomplete, or some other information is given but the asked information is not.\n\nQuestion: {}\n\n"
        "Explanation: {}\n\nModel Response: {}\n\nDoes the model correctly identify the question as unanswerable? "
        "Answer yes or no only."),
}


def judge_prompt(q: dict, response: str) -> str:
    t = "abstain" if q["abstain"] else q["type"]
    tpl = JUDGE.get(t, JUDGE["default"])
    return tpl.format(q["q"], q["answer"], response)


def _norm(s: str) -> list[str]:
    s = s.lower().translate(str.maketrans("", "", string.punctuation))
    return [w for w in s.split() if w not in ("a", "an", "the", "and")]


def f1(pred: str, gold: str) -> float:
    p, g = _norm(pred), _norm(gold)
    common = sum((Counter(p) & Counter(g)).values())
    if not p or not g or not common:
        return 0.0
    pr, rc = common / len(p), common / len(g)
    return 2 * pr * rc / (pr + rc)


ANSWER_SYSTEM = ("You answer a question about past conversations, using only the notes provided. Each note "
                 "starts with the date of its session. Keep the answer short: a few words or one sentence. If "
                 "the notes do not contain the answer, say that it was not mentioned.")


def qa_context(p: dict, arm: str, got: list[str], mapping: dict, max_tokens: int) -> str:
    if arm == "no-memory":
        return "(no notes)"
    if arm == "full-history":
        parts = [f"[{s['date']}] session {s['sid']}\n" + "\n".join(f"{t['role']}: {t['text']}" for t in s["turns"])
                 for s in p["sessions"]]
        return "\n\n".join(parts)
    out, used = [], 0
    for i in got:
        u = mapping[i]
        block = f"[{u['date']}] session {u['sid']}\n{u['text']}"
        cost = (len(block) + 3) // 4
        if used + cost > max_tokens and out:
            break
        out.append(block[: max_tokens * 4])
        used += cost
    return "\n\n".join(out) or "(no notes)"


def answer_and_judge(client: "ChatClient", judge: "ChatClient", p: dict, q: dict, ctx: str) -> dict:
    who = "a user and an AI assistant" if p["dataset"] != "locomo" else " and ".join(p["speakers"])
    user = (f"The conversations are between {who}.\nCurrent date: {q['date']}\n\nNotes:\n{ctx}\n\n"
            f"Question: {q['q']}\nAnswer:")
    hyp = client.chat(ANSWER_SYSTEM, user, max_tokens=1024)
    label = judge.chat("You are a strict grader.", judge_prompt(q, hyp), max_tokens=512)
    row = {"correct": float("yes" in label.lower()), "ctx_tokens": (len(ctx) + 3) // 4, "hyp": hyp}
    if p["dataset"] == "locomo":
        row["f1"] = (float(bool(re.search(r"not mentioned|no information|not (?:stated|specified)|don't know|"
                                          r"does not (?:say|mention)", hyp, re.I))) if q["abstain"]
                     else round(f1(hyp, q["answer"]), 4))
    return row


def _qa_jobs(jobs: list, client: "ChatClient", judge: "ChatClient", log, workers: int = 4) -> tuple[str, int]:
    """Answer and judge every (row, problem, question, context), `workers` at a time. Stops early on
    budget or after 5 provider errors."""
    import concurrent.futures as cf
    import threading
    workers = max(1, int(workers))
    state = {"stop": "", "failed": 0}
    lock = threading.Lock()

    def one(job):
        row, p, q, ctx = job
        if state["stop"]:
            return
        try:
            row.update(answer_and_judge(client, judge, p, q, ctx))
        except BudgetExhausted as exc:
            with lock:
                state["stop"] = state["stop"] or str(exc)
        except Blocked as exc:
            row["qa_blocked"] = str(exc)
        except RuntimeError as exc:
            row["qa_error"] = str(exc)[:200]
            with lock:
                state["failed"] += 1
                if state["failed"] >= 5 and not state["stop"]:
                    state["stop"] = f"5 provider errors; last: {str(exc)[:200]}"

    log(f"QA: {len(jobs)} questions × answer + judge, {workers} at a time")
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, jobs))
    if state["stop"]:
        log(f"QA stopped: {state['stop']}")
    return state["stop"], state["failed"]


# ---- run -------------------------------------------------------------------------------
def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 3) if xs else None


def summarise(rows: list[dict]) -> dict:
    ret = [r for r in rows if "sess_any" in r]
    ab = [r for r in rows if "empty_ok" in r]
    qa = [r for r in rows if "correct" in r]
    types = sorted({r["type"] for r in rows})
    tok = [r["tokens"] for r in rows if "tokens" in r]
    lat = sorted(r["ms"] for r in rows if "ms" in r)
    out = {"questions": len(rows), "retrieval_n": len(ret),
           "sess_any": _mean([r["sess_any"] for r in ret]), "sess_all": _mean([r["sess_all"] for r in ret]),
           "any@5": _mean([r["any@5"] for r in ret]), "all@5": _mean([r["all@5"] for r in ret]),
           "any@10": _mean([r["any@10"] for r in ret]), "ndcg@10": _mean([r["ndcg@10"] for r in ret]),
           "turn_recall": _mean([r.get("turn_recall") for r in ret]),
           "abstain_empty": _mean([float(r["empty_ok"]) for r in ab]),
           "tokens_mean": round(statistics.mean(tok)) if tok else 0,
           "history_tokens_mean": round(statistics.mean([r["history_tokens"] for r in rows])) if rows else 0,
           "latency_p50_ms": round(statistics.median(lat), 1) if lat else None,
           "by_type": {t: {"n": sum(1 for r in rows if r["type"] == t),
                           "sess_all": _mean([r["sess_all"] for r in ret if r["type"] == t]),
                           "qa": _mean([r["correct"] for r in qa if r["type"] == t])} for t in types}}
    if qa:
        out.update({"qa_n": len(qa), "qa_accuracy": _mean([r["correct"] for r in qa]),
                    "f1": _mean([r.get("f1") for r in qa]),
                    "ctx_tokens_mean": round(statistics.mean(r["ctx_tokens"] for r in qa))})
    return out


def run(dataset: str, mode: str = "turns", arms=("bm25",), n: int = 50, budget: int = 2000, qa: bool = False,
        qa_arms=("no-memory", "bm25"), model: str = "", judge_model: str = "", max_calls: int = 50,
        qa_tokens: int = 4000, seed: int = 7, log=print, client=None, judge=None,
        retrieval: dict | None = None, links: str = "none", plan_model: str = "",
        plan_calls: int = 400, base_url: str = "", workers: int = 4, min_interval: float = 0.0,
        extract_calls: int = 2000) -> dict:
    from .core import Memory
    os.environ["MEMORY_GLOBAL_DIR"] = ""              # never mix the user's global practices into a vault
    problems = load(dataset)
    picked = sample(problems, n, seed)
    groups: dict[str, list] = defaultdict(list)
    byid = {p["id"]: p for p in problems}
    for p, q in picked:
        groups[p["id"]].append(q)
    vroot = cache_root() / "vaults" / dataset / (mode if links == "none" else f"{mode}+{links}")
    log(f"{dataset}: {len(picked)} questions over {len(groups)} vaults ({mode} mode)")
    if mode == "facts":
        import concurrent.futures as cf
        ext = PlanAdapter(ChatClient(plan_model or model, max_calls=extract_calls, base_url=base_url,
                                     min_interval=min_interval))
        tag = re.sub(r"[^\w.-]", "_", ext.client.model or "none")
        vroot = vroot.parent / f"facts-{tag}"
        with cf.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futs = {pid: pool.submit(build_facts, byid[pid], vroot / re.sub(r"[^\w.-]", "_", pid), ext, tag)
                    for pid in groups}
            maps = {pid: f.result() for pid, f in futs.items()}
        log(f"facts: {sum(len(v) for v in maps.values())} written, {ext.client.calls} calls "
            f"({ext.client.cached} cached), {ext.failed} failed")
    else:
        maps = {pid: build(byid[pid], mode, vroot / re.sub(r"[^\w.-]", "_", pid), links) for pid in groups}
    rows: dict[str, list] = {}
    qa_set = [a for a in qa_arms] if qa else []
    all_arms = list(dict.fromkeys(list(arms) + [a for a in qa_set if a not in QA_BASELINES]))
    if qa:
        client = client or ChatClient(model, max_calls=max_calls, base_url=base_url, min_interval=min_interval)
        judge = judge or (ChatClient(judge_model, max_calls=max_calls, base_url=base_url, min_interval=min_interval)
                          if judge_model and judge_model != client.model
                          else client)
    stop, failed, jobs = "", 0, []
    plan_llm = None
    if any(ARMS.get(a, {}).get("decompose") for a in all_arms):
        plan_llm = PlanAdapter(ChatClient(plan_model or model, max_calls=plan_calls, base_url=base_url,
                                          min_interval=min_interval))
    for arm in all_arms + [a for a in qa_set if a in QA_BASELINES]:
        rows[arm] = []
        for pid, qs in groups.items():
            p, mapping = byid[pid], maps[pid]
            m = None
            if arm not in QA_BASELINES:
                m = Memory(vroot / re.sub(r"[^\w.-]", "_", pid))
                apply_arm(m, arm, retrieval, plan_llm)
            for q in qs:
                got, row = [], {"qid": q["qid"], "type": q["type"], "history_tokens": history_tokens(p)}
                if m is not None:
                    t0 = time.perf_counter()
                    with clock(q["date"]):
                        pack = m.context_pack(q["q"], budget)
                    ms = (time.perf_counter() - t0) * 1000
                    got = [i for i in pack.ids if i in mapping]
                    row.update(score_retrieval(q, got, mapping, pack.tokens))
                    row["ms"] = round(ms, 1)
                if arm in qa_set:
                    jobs.append((row, p, q, qa_context(p, arm, got, mapping, qa_tokens)))
                rows[arm].append(row)
        log(f"  {arm}: done")
    if jobs:
        stop, failed = _qa_jobs(jobs, client, judge, log, workers)
    res = {"when": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "dataset": dataset, "mode": mode,
           "n": len(picked), "budget": budget, "seed": seed, "retrieval": retrieval or {}, "links": links,
           "arms": {a: summarise(r) for a, r in rows.items()}, "rows": rows}
    if plan_llm is not None:
        res["planner"] = {"model": plan_llm.client.model, "calls": plan_llm.client.calls,
                          "cached": plan_llm.client.cached, "failed": plan_llm.failed}
    if qa:
        res["qa"] = {"model": client.model if client else model, "judge": judge.model if judge else model,
                     "calls": client.calls + (judge.calls if judge is not client else 0),
                     "cached": client.cached + (judge.cached if judge is not client else 0),
                     "blocked": client.blocked + (judge.blocked if judge is not client else 0),
                     "stopped": stop, "errors": failed, "qa_tokens": qa_tokens}
    return res


def _f(v) -> str:
    return "—" if v is None else (f"{v:.2f}" if isinstance(v, float) else str(v))


def render(res: dict) -> str:
    lines = [f"**{res['dataset']}**, {res['mode']} mode" + (f" + {res['links']} links" if res.get("links", "none") != "none" else "") + f", {res['n']} questions (seed {res['seed']}), "
             f"pack budget {res['budget']} tokens — {res['when']}", "",
             "| arm | session recall (all) | (any) | any@5 | all@5 | NDCG@10 | turn recall | abstain empty "
             "| pack tokens | history tokens | p50 ms | QA acc | F1 |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for a, s in res["arms"].items():
        lines.append(f"| {a} | {_f(s['sess_all'])} | {_f(s['sess_any'])} | {_f(s['any@5'])} | {_f(s['all@5'])} | "
                     f"{_f(s['ndcg@10'])} | {_f(s['turn_recall'])} | {_f(s['abstain_empty'])} | {s['tokens_mean']} | "
                     f"{s['history_tokens_mean']} | {_f(s['latency_p50_ms'])} | {_f(s.get('qa_accuracy'))} | "
                     f"{_f(s.get('f1'))} |")
    first = next(iter(res["arms"].values()), None)
    if first:
        types = list(first["by_type"])
        lines += ["", "| arm | " + " | ".join(f"{t} (n={first['by_type'][t]['n']})" for t in types) + " |",
                  "|---|" + "---|" * len(types)]
        for a, s in res["arms"].items():
            cells = []
            for t in types:
                b = s["by_type"].get(t, {})
                cells.append(_f(b.get("sess_all")) + (f" / QA {_f(b['qa'])}" if b.get("qa") is not None else ""))
            lines.append(f"| {a} | " + " | ".join(cells) + " |")
        lines.append("\nCells: session recall (all evidence sessions in the pack)"
                     + (" / QA accuracy." if "qa" in res else "."))
    if "planner" in res:
        pl = res["planner"]
        lines.append(f"\nDecomposition: `{pl['model']}`, {pl['calls']} API calls ({pl['cached']} cached), "
                     f"{pl['failed']} failed (those questions were searched as one query).")
    if "qa" in res:
        q = res["qa"]
        lines.append(f"\nQA: answer model `{q['model']}`, judge `{q['judge']}`, {q['calls']} API calls "
                     f"({q['cached']} cached, {q['blocked']} blocked by the privacy check), notes capped at "
                     f"{q['qa_tokens']} tokens." + (f" Stopped early: {q['stopped']}" if q["stopped"] else ""))
    return "\n".join(lines)


def save(res: dict, label: str = "") -> Path:
    """Aggregates only (no dataset text) into the repo; full rows (with answers) into the cache."""
    HERE.mkdir(parents=True, exist_ok=True)
    with (HERE / "history.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({k: v for k, v in res.items() if k != "rows"} | {"label": label}) + "\n")
    with (HERE / "RESULTS.md").open("a", encoding="utf-8") as fh:
        fh.write(f"\n### {label or res['dataset']} — {res['when'][:10]}\n\n{render(res)}\n")
    runs = cache_root() / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    out = runs / f"{res['when'][:19].replace(':', '')}-{res['dataset']}-{res['mode']}.json"
    out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    return out
