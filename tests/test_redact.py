import pytest

from fieldbook_memory import redact
from fieldbook_memory.observer.preprocess import redact as pre_redact

SECRETS = [
    ("sk-ant-api03-abcdefghijklmnopqrstuvwx", "openai-anthropic-key"),
    ("sk_live_51HxAbCdEfGhIjKlMnOpQr", "stripe-key"),
    ("AKIAABCDEFGHIJKLMNOP", "aws-access-key"),
    ("AIzaSyA1234567890abcdefghijklmnopqrstuv", "google-api-key"),
    ("ghp_" + "a" * 36, "github-token"),
    ("github_pat_" + "A1_" * 20, "github-token"),
    ("glpat-abcdefghij1234567890", "gitlab-token"),
    ("hf_" + "b" * 34, "huggingface-token"),
    ("xoxb-1234567890-abcdef", "slack-token"),
    ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U", "jwt"),
    ("Authorization: Bearer abc.def.ghi", "bearer-header"),
    ("postgres://admin:s3cretPass@db.internal:5432/app", "url-credentials"),
    ("//registry.npmjs.org/:_authToken=npm_abcdef123456", "npm-token"),
    ("password = hunter2", "assignment"),
    ('api_key: "abcd-1234"', "assignment"),
    ("-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----", "private-key"),
]


@pytest.mark.parametrize("text,rule", SECRETS)
def test_each_rule_redacts(text, rule):
    out, n = redact.redact_count(f"before {text} after")
    assert n >= 1 and redact.REDACTED in out
    assert "before" in out and "after" in out
    assert rule in {name for name, _ in redact.find(text)}
    assert not redact.find(out)                       # idempotent: nothing left to find
    assert redact.redact(out) == out


@pytest.mark.parametrize("text", [
    "token: the parser splits words on whitespace",
    "Set the max token = 512 for the planner.",
    "password policy is documented in the wiki",
    "see https://example.com/docs and git@github.com:org/repo.git",
    "D-0012 applies_to part-bracket-rev-c; seed 0.5 mm",
    "secret: none",
])
def test_prose_is_left_alone(text):
    assert redact.redact(text) == text


def test_preprocess_uses_shared_rules():
    assert pre_redact("key glpat-abcdefghij1234567890") == "key [REDACTED]"


def test_store_write_redacts_and_tags(mem):
    r = mem.record_decision("Use the staging DB", "Connect with postgres://app:Pa55word!@db:5432/x.",
                            force=True)
    e = mem.store.get(r.split()[1])
    assert "Pa55word" not in e.path.read_text(encoding="utf-8")
    assert "redacted" in e.tags and e.id in r


def test_redaction_can_be_turned_off(mem):
    mem.store.mem_dir.mkdir(parents=True, exist_ok=True)
    (mem.store.mem_dir / "project.toml").write_text("[security]\nredact = false\n", encoding="utf-8")
    assert mem.cfg.redact is False
    r = mem.record_decision("Keep it", "password = hunter2 on the test rig", force=True)
    assert "hunter2" in mem.store.get(r.split()[1]).path.read_text(encoding="utf-8")


def test_remember_with_secret_is_refused(mem):
    from fieldbook_memory.observer.pipeline import propose_manual
    msg = propose_manual(mem, "practice", "Deploy key", "Use api_key=abc123XYZ789 for deploys")
    assert msg.startswith("Not proposed") and "secret" in msg


def test_proposal_save_redacts(mem):
    from fieldbook_memory.observer.proposals import Proposal
    p = mem.proposals.create(Proposal(id="", kind="practice", title="Token",
                                      statement="export TOKEN=ghp_" + "z" * 36,
                                      evidence=[{"quote": "ghp_" + "z" * 36}]))
    text = p.path.read_text(encoding="utf-8")
    assert "ghp_" not in text and "[REDACTED]" in text


def test_scan_and_fix(mem, tmp_path):
    (mem.store.mem_dir / "practices").mkdir(parents=True, exist_ok=True)
    f = mem.store.mem_dir / "practices" / "P-0099-x.md"
    f.write_text('---\nid: "P-0099"\nkind: "practice"\ntitle: "x"\n---\n\nuse sk-abcdefghijklmnopqrstuv\n',
                 encoding="utf-8")
    agents = mem.root / "AGENTS.md"
    agents.write_text("token = abcd1234efgh\n", encoding="utf-8")
    found = redact.scan(mem.store.mem_dir, extra=[agents])
    assert len(found) == 2
    fixed = redact.scan(mem.store.mem_dir, fix=True, extra=[agents])
    assert all("redacted" in x for x in fixed)
    assert redact.scan(mem.store.mem_dir, extra=[agents]) == []


def test_guard_blocks_secret(mem):
    from fieldbook_memory import guard
    files = {".agent-memory/practices/P-0001-x.md": '---\nid: "P-0001"\n---\n\npassword = hunter2\n',
             "AGENTS.md": "fine text", "src/app.py": "password = hunter2"}
    probs = guard.check(mem, list(files), read=files.get)
    assert len(probs) == 1 and "secret" in probs[0] and "P-0001" in probs[0]
