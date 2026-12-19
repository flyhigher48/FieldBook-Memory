"""Fact extraction: short, dated, standalone facts from a session, each backed by a verbatim quote.

Decisions, lessons and practices go through review as proposals. Facts are different: they are the
small things said in passing ("the staging database moved to db-02", "Sam owns the export job",
"I prefer metric units") that later questions depend on. The observer writes them straight into
the vault as `fact` entries:

    - each fact must quote the session word for word (the same quote check the observer uses), so a
      fact the model made up is dropped;
    - a newer fact about the same subject supersedes the older one (knowledge updates); the old one
      stays for history questions;
    - facts never reach AGENTS.md, exports, team vaults or the review inbox, and rank below
      reviewed entries (retrieval.FACT_WEIGHT).

On by default whenever an observer model is configured. Turn it off or on per project with
`fieldbook facts off|on` (or `/facts off|on` in OpenCode), which sets `[observer] facts` in
project.toml; FIELDBOOK_FACTS=0|1 overrides it for one process. No model, no facts.
"""
from __future__ import annotations

import os
import re

from .checks import quote_present
from .preprocess import Batch

SYSTEM = (
    "You extract facts worth remembering from a conversation between a user and a coding/engineering "
    "assistant, so they can be found in later sessions. A fact is one short standalone sentence about the "
    "user, the project, people, places, things, numbers, dates, settings, preferences or events, e.g. "
    "'The staging database moved to db-02 on 3 May.' Write it so it makes sense without the conversation: "
    "no 'he', 'it' or 'this'; resolve relative dates with the session date. Skip small talk, questions, "
    "general knowledge, and anything the assistant only suggested and the user did not confirm. For each "
    "fact give: msg (the [m..] reference of the message it comes from), quote (exact words copied from "
    "that message, 3 to 30 words), subject (2 to 6 words naming what the fact is about, specific enough "
    "that a later fact with the same subject replaces it, e.g. 'staging database host'), and fact. "
    "At most {max} facts; fewer is fine; none is fine. Return JSON: {{\"facts\": [{{\"msg\": \"m1\", "
    "\"quote\": \"...\", \"subject\": \"...\", \"fact\": \"...\"}}]}}")
MAX_PER_BATCH = 12
MAX_TOKENS = 4000          # room for reasoning models, which think before they answer
SPEAKERS = ("user", "assistant", "document")


def enabled(cfg) -> bool:
    env = os.environ.get("FIELDBOOK_FACTS", "").strip().lower()
    if env in ("0", "false", "off", "no"):
        return False
    if env in ("1", "true", "on", "yes"):
        return True
    return bool(getattr(getattr(cfg, "observer", None), "facts", True))


def subject_key(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (s or "").lower()))[:80]


def extract(llm, batch: Batch, day: str = "") -> tuple[list[dict], dict]:
    """→ (facts, info). Each fact: {"msg", "speaker", "quote", "subject", "fact"}."""
    info = {"raw": 0, "dropped": 0}
    if llm is None or not getattr(llm, "can_chat", False):
        return [], info
    msgs = [m for m in batch.msgs if m.speaker in SPEAKERS and not m.context_only]
    if not msgs:
        return [], info
    prompt = (f"Session date: {day}\n\n" if day else "") + batch.render()
    try:
        data = llm.chat_json(SYSTEM.format(max=MAX_PER_BATCH), prompt, MAX_TOKENS)
    except Exception as exc:                       # the observer must never fail on this step
        info["error"] = str(exc)[:200]
        return [], info
    raw = data.get("facts") if isinstance(data, dict) else None
    out, seen = [], set()
    for f in (raw if isinstance(raw, list) else [])[:MAX_PER_BATCH * 2]:
        info["raw"] += 1
        if not isinstance(f, dict):
            info["dropped"] += 1
            continue
        fact = " ".join(str(f.get("fact") or "").split())
        quote = " ".join(str(f.get("quote") or "").split())
        m = batch.get(str(f.get("msg") or ""))
        ok = (m is not None and m.speaker in SPEAKERS and not m.context_only and 8 <= len(fact) <= 300
              and len(quote) >= 8 and quote_present(quote, m.text))
        if not ok or fact.lower() in seen:
            info["dropped"] += 1
            continue
        seen.add(fact.lower())
        out.append({"msg": m.ref, "speaker": m.speaker, "quote": quote[:400],
                    "subject": " ".join(str(f.get("subject") or "").split())[:80], "fact": fact})
    return out[:MAX_PER_BATCH], info


def save(mem, facts: list[dict], session: str = "", day: str = "", model: str = "") -> list[str]:
    """Write facts as entries. Skips exact repeats; a fact whose subject matches an active fact
    supersedes it. → new entry ids."""
    from ..store import now
    day = day or now()[:10]
    active = [e for e in mem.store.all() if e.kind == "fact" and e.status == "accepted"]
    by_subject = {e.attrs.get("subject"): e for e in active if e.attrs.get("subject")}
    texts = {" ".join(e.section("Fact").lower().split()) for e in active}
    ids = []
    for f in facts:
        norm = " ".join(f["fact"].lower().split())
        if norm in texts:
            continue
        key = subject_key(f["subject"])
        old = by_subject.get(key) if key else None
        body = (f"## Fact\n\n{f['fact']}\n\n## Source\n\n> {f['quote']}\n\n"
                f"{f['speaker'].capitalize()}, session {session or '?'}, {day}.")
        e = mem.store.create("fact", f["fact"][:120], body, tags=["fact"], supersedes=old.id if old else "",
                             exportable=False, valid_from=day,
                             origin=f"observer:{session}" if session else "observer",
                             origin_model=model, attrs={"subject": key, "session": session} if key else
                             {"session": session})
        texts.add(norm)
        if key:
            by_subject[key] = e
        ids.append(e.id)
    return ids


def run(mem, llm, batch: Batch, session: str = "", day: str = "") -> dict:
    facts, info = extract(llm, batch, day)
    ids = save(mem, facts, session, day, getattr(llm, "model", "") or "") if facts else []
    return {"ids": ids, **info}
