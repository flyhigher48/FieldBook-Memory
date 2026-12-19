import pytest

from conftest import FIXTURES
from fieldbook_memory.lessons import match, normalize, parse_abaqus

ABQ = FIXTURES / "abaqus"


@pytest.mark.parametrize("line, expected", [
    (" ***ERROR: TOO MANY ATTEMPTS MADE FOR THIS INCREMENT", "too many attempts made for this increment"),
    ("***WARNING: SOLVER PROBLEM. ZERO PIVOT WHEN PROCESSING NODE 4711 INSTANCE PART-1-1 D.O.F. 2",
     "solver problem zero pivot when processing node instance d o f"),
    ("***ERROR: MATERIAL AL7075_T6 NOT FOUND FOR SECTION Section-1 IN INPUT FILE C:\\Users\\me\\m\\b.inp LINE 1234",
     "material al t not found for section section in input file line"),
    ("OVERCLOSURE AT NODE BOLT-1.1123 IS 2.31E-03", "overclosure at node is"),
])
def test_normalize(line, expected):
    assert normalize(line) == expected


def test_normalize_is_stable_across_ids_and_numbers():
    a = normalize("***WARNING: ZERO PIVOT WHEN PROCESSING NODE 4711 INSTANCE PART-1-1 D.O.F. 2")
    b = normalize("***WARNING: ZERO PIVOT WHEN PROCESSING NODE 99 INSTANCE HOUSING-2-1 D.O.F. 3")
    assert a == b


@pytest.mark.parametrize("name, signature", [
    ("too_many_attempts.msg", "too many attempts made for this increment"),
    ("excessive_distortion.msg", "time increment required is less than the minimum specified"),
    ("zero_pivot.dat", "solver problem zero pivot when processing node instance d o f"),
    ("negative_eigen.msg", "the analysis has not been completed negative eigenvalues in step"),
    ("job_failed.sta", "the analysis has not been completed"),
    ("material_missing.dat", "material al t not found for section section in input file line"),
])
def test_parse_fixtures(name, signature):
    msgs = parse_abaqus((ABQ / name).read_text(encoding="utf-8"))
    sigs = [m["signature"] for m in msgs]
    assert signature in sigs, sigs


def test_errors_sorted_first_and_multiline_joined():
    msgs = parse_abaqus((ABQ / "too_many_attempts.msg").read_text(encoding="utf-8"))
    assert msgs[0]["severity"] == "ERROR"
    warn = next(m for m in msgs if m["severity"] == "WARNING")
    assert "cutback will be attempted" in warn["signature"]          # continuation line joined
    assert all(m["severity"] != "NOTE" for m in msgs)


def test_match_exact_then_bm25(bracket):
    m = bracket
    m.record_lesson("Zero pivot from unconstrained hinge pin", "solver reports zero pivot at hinge pin nodes",
                    cause="pin not constrained in rotation", fix="add a rotational spring or tie",
                    tags=["pivot"])   # no signatures → BM25 only
    lessons = m.store.all()
    hits = match((ABQ / "too_many_attempts.msg").read_text(encoding="utf-8"), lessons)
    assert hits[0]["entry"].id == "L-0001" and hits[0]["score"] == 1.0
    hits = match((ABQ / "zero_pivot.dat").read_text(encoding="utf-8"), lessons)
    assert hits and hits[0]["entry"].id == "L-0002" and hits[0]["score"] < 1.0
    assert match("all good, analysis completed", lessons) == []


def test_match_error_expands_fixed_by_and_saves_last_error(bracket):
    r = bracket.match_error(path=str(ABQ / "too_many_attempts.msg"))
    assert r["ids"] == ["L-0001"]
    assert "↳ fixed_by D-0001" in r["text"] and r["text"].startswith("<memory>")
    assert bracket.last_error()["signatures"][0] == "too many attempts made for this increment"
    # /lesson flow: a new lesson takes its signatures from the last error
    r2 = bracket.record_lesson("Another stall", "stalls", use_last_error=True, force=True)
    assert r2.startswith("Saved L-0002")
    assert bracket.store.get("L-0002").signatures[0] == "too many attempts made for this increment"
    assert "abaqus-2024" in bracket.store.get("L-0002").tags     # solver version tag


def test_no_match_text(bracket):
    t = bracket.match_error_text((ABQ / "material_missing.dat").read_text(encoding="utf-8"))
    assert t.startswith("No recorded lesson matches")
    assert "material al t not found" in t
