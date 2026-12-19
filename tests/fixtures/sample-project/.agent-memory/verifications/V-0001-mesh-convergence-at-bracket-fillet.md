---
id: "V-0001"
kind: "verification"
title: "Mesh convergence at bracket fillet"
status: "accepted"
tags: []
created: "2026-12-07T19:11:43-05:00"
updated: "2026-12-07T19:11:43-05:00"
links: [{"rel": "applies_to", "to": "part-bracket-rev-c"}, {"rel": "applies_to", "to": "load_case-lc1-static-5-kn"}]
evidence: [{"path": "models/bracket_static.inp", "sha256": "715d44984dcdffe8215f334a7680d1691f246e9548fc8a9b91139b58a41e39b6", "size": 107, "mode": "full", "recorded": "2026-12-07T19:11:43-05:00"}]
quantities: [{"name": "peak von Mises @ fillet", "value": 412.3, "unit": "MPa", "criterion": "delta < 2% between last two meshes", "passed": true, "mesh_size": "0.5 mm"}]
---

# Mesh convergence at bracket fillet

## Objective

Peak stress at the fillet converged

## Method

Three global seeds 1.0 / 0.7 / 0.5 mm, C3D10M

## Results

412.3 MPa at 0.5 mm, 405.0 MPa at 0.7 mm

## Conclusion

Converged at 0.5 mm: change 1.8% against a 2% criterion.

## Links

<!-- generated from front-matter `links`; edit them there or with memory_link -->
- applies_to [[part-bracket-rev-c]]
- applies_to [[load_case-lc1-static-5-kn]]
