"""Build the synthetic retrieval-benchmark vault (deterministic).

    python bench/retrieval/make_vault.py [OUT_DIR]      (default: bench/retrieval/vault)

Eight parts, each with a decision, an assumption, a verification and a lesson;
some decisions superseded (history questions); global practices; and
questions.toml with expected IDs, including questions that must get an empty
pack. This is a regression harness for the retrieval code: write your own
questions against your real vault for numbers that mean something.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

PARTS = [
    # name, element, why, material, E, bc, error, fix, seed
    ("Bracket Rev C", "C3D10M", "avoids volumetric locking under bolt-head contact", "Al 7075-T6", "71.7 GPa",
     "bolt holes fully fixed", "TOO MANY ATTEMPTS MADE FOR THIS INCREMENT", "contact stabilization factor 1e-4", "0.5 mm"),
    ("Hinge Arm", "C3D8R", "hex sweep is possible along the arm and gives cheaper runs", "Steel S355", "210 GPa",
     "pin modelled as kinematic coupling", "EXCESSIVE DISTORTION AT 12 INTEGRATION POINTS",
     "enhanced hourglass control and finer seed at the eye", "1.0 mm"),
    ("Mounting Plate", "S4R", "plate is thin, thickness 3 mm, shells capture bending", "Al 6061-T6", "68.9 GPa",
     "simply supported edges on the rig clamps", "ZERO PIVOT IN SYSTEM OF EQUATIONS",
     "remove the duplicate tie constraint at the stiffener", "2.0 mm"),
    ("Pump Housing", "C3D10", "cast geometry with many cores cannot be hex meshed", "Cast iron GJL-250", "110 GPa",
     "flange bolted to a rigid base", "NEGATIVE EIGENVALUES IN THE SYSTEM MATRIX",
     "switch the gasket to a gasket element with defined thickness behaviour", "1.5 mm"),
    ("Drive Shaft", "C3D20R", "keyway stress concentration needs quadratic hexes", "Steel 42CrMo4", "205 GPa",
     "bearing seats as radial constraints", "TIME INCREMENT REQUIRED IS LESS THAN THE MINIMUM SPECIFIED",
     "ramp the torque over two steps instead of one", "0.8 mm"),
    ("Gearbox Cover", "C3D10M", "bolt bosses contact the housing so modified tets are needed", "Al A356-T6", "72.4 GPa",
     "cover bolts with 8 kN preload", "SEVERE DISCONTINUITY ITERATIONS DID NOT CONVERGE",
     "softened exponential contact pressure-overclosure at the gasket face", "1.2 mm"),
    ("Wing Rib", "S4R5", "thin-walled rib, reduced integration shells are efficient", "Al 2024-T3", "73.1 GPa",
     "spar caps tied to rib flanges", "RIGID BODY MOTION DETECTED IN STEP-1",
     "add soft springs at the lightening holes during the first step", "4.0 mm"),
    ("Cable Clamp", "C3D8I", "bending of the clamp tongue needs incompatible modes", "Spring steel 51CrV4", "206 GPa",
     "cable represented as an analytical rigid cylinder", "MATERIAL SPRING_STEEL NOT FOUND",
     "rename the material card to match the section assignment", "0.6 mm"),
]

PRACTICES = [
    ("Record the mesh seed in every verification", "Every verification states the mesh seed and element type.",
     "Convergence claims cannot be compared otherwise."),
    ("Run a datacheck before submitting jobs", "Always run abaqus datacheck before a full submission.",
     "It catches missing materials and section errors in seconds."),
    ("Keep units in N, mm, s, tonne, MPa", "All models use the N-mm-s-tonne-MPa unit system.",
     "Mixing unit systems caused a wrong mass once."),
    ("Name load cases LC<n>-<description>", "Load cases follow the LC1-static-5kN naming.",
     "Scripts parse the load case names."),
    ("Store solver logs next to the input deck", "Keep .msg/.sta/.dat next to the .inp in the job folder.",
     "match_error and evidence paths depend on it."),
]


def build(out: Path) -> list[dict]:
    if out.exists():
        shutil.rmtree(out)
    (out / ".git").mkdir(parents=True)
    os.environ["MEMORY_GLOBAL_DIR"] = ""
    from fieldbook_memory.core import Memory
    m = Memory(out)
    (m.store.mem_dir).mkdir(parents=True, exist_ok=True)
    (m.store.mem_dir / "project.toml").write_text(
        '[constants]\nunits = "N, mm, s, tonne, MPa"\nsolver = "Abaqus 2024"\n', encoding="utf-8")
    qs: list[dict] = []
    for i, (part, el, why, mat, E, bc, err, fix, seed) in enumerate(PARTS):
        m.entity_upsert("part", part)
        pid = m._entity_match("part", part, []).id
        m.entity_upsert("material", mat)
        mid = m._entity_match("material", mat, []).id
        old = ""
        if i % 3 == 0:     # an older, superseded choice
            r = m.record_decision(f"Use C3D4 for the {part}", "Mesh with linear tets C3D4.",
                                  rationale="first quick model", applies_to=[pid], force=True)
            old = r.split()[1]
        r = m.record_decision(f"Use {el} for the {part}", f"Mesh the {part} with {el} elements.",
                              rationale=why.capitalize() + ".", applies_to=[pid], supersedes=old, force=True)
        d = r.split()[1]
        r = m.record_assumption(f"{mat} linear elastic for the {part}", f"Isotropic linear elastic, E = {E}.",
                                basis="material datasheet", applies_to=[pid, mid], force=True)
        a = r.split()[1]
        r = m.record_assumption(f"{part} boundary condition", f"{bc.capitalize()}.",
                                validity_range="static loads", applies_to=[pid], force=True)
        bcid = r.split()[1]
        r = m.record_verification(f"Mesh convergence of the {part}", objective="peak stress converged",
                                  method=f"three seeds down to {seed}, {el}",
                                  conclusion=f"Converged at a {seed} seed.",
                                  quantities=[{"name": "peak von Mises change", "value": 1.5, "unit": "%",
                                               "criterion": "<2%", "passed": True, "mesh_size": seed}],
                                  applies_to=[pid], force=True)
        v = r.split()[1]
        m.link(d, "verified_by", v)
        r = m.record_lesson(f"{err.title()[:40]} in the {part} model", f"The job stops with {err}.",
                            cause="see fix", fix=fix.capitalize() + ".", signatures=[err], applies_to=[pid],
                            force=True)
        lsn = r.split()[1]
        short = part.lower()
        qs += [
            {"q": f"why do we use {el} for the {short}?", "expect": [d], "intent": "why"},
            {"q": f"what material model is assumed for the {short}?", "expect": [a], "intent": "why"},
            {"q": f"how is the {short} supported, which boundary condition?", "expect": [bcid], "intent": "why"},
            {"q": f"is the {short} mesh converged?", "expect": [v], "intent": "status"},
            {"q": f"the {short} job fails with {err.lower()}, how do we fix it?", "expect": [lsn], "intent": "error"},
            {"q": f"{err.lower()}", "expect": [lsn], "intent": "error"},
        ]
        if old:
            qs.append({"q": f"what element type did we use previously for the {short}, before the change?",
                       "expect": [old], "intent": "history"})
    for t, rule, why in PRACTICES:
        r = m.add_practice(t, rule, why, force=True)
        qs.append({"q": t.lower().replace("record", "do we record").replace("run a", "should we run a") + "?",
                   "expect": [r.split()[1]], "intent": "how"})
    for q in ("write a haiku about spring", "what is the capital of France?", "how do I center a div in CSS?",
              "plan the team offsite agenda", "summarise this email thread for me",
              "translate good morning into German", "what's a good name for a cat?",
              "explain how transformers attention works"):
        qs.append({"q": q, "expect": [], "intent": "none"})
    return qs


def write_questions(qs: list[dict], path: Path) -> None:
    lines = ["# Retrieval benchmark questions (generated by make_vault.py)",
             "# expect = IDs that should be in the pack; empty = the pack should hold no entries", ""]
    for q in qs:
        lines += ["[[q]]", f"q = {json.dumps(q['q'])}", f"expect = {json.dumps(q['expect'])}",
                  f"intent = {json.dumps(q['intent'])}", ""]
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "vault"
    qs = build(out)
    write_questions(qs, HERE / "questions.toml")
    print(f"{out}: {len(qs)} questions")
