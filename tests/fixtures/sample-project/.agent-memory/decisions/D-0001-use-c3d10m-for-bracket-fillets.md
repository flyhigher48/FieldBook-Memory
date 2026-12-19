---
id: "D-0001"
kind: "decision"
title: "Use C3D10M for bracket fillets"
status: "accepted"
tags: ["mesh", "elements"]
created: "2026-12-07T19:11:43-05:00"
updated: "2026-12-07T19:11:43-05:00"
links: [{"rel": "applies_to", "to": "part-bracket-rev-c"}, {"rel": "applies_to", "to": "model_file-bracket-static-inp"}, {"rel": "verified_by", "to": "V-0001"}]
evidence: [{"path": "models/bracket_static.inp", "sha256": "715d44984dcdffe8215f334a7680d1691f246e9548fc8a9b91139b58a41e39b6", "size": 107, "mode": "full", "recorded": "2026-12-07T19:11:43-05:00"}]
---

# Use C3D10M for bracket fillets

## Context

Fillets are in contact with the bolt head washer.

## Decision

Mesh the fillet region with C3D10M modified tets.

## Rationale

Avoids volumetric locking and gives better contact pressure than C3D10.

## Alternatives considered

C3D10 (pressure oscillation at contact); hex sweep (fillet geometry not sweepable).

## Links

<!-- generated from front-matter `links`; edit them there or with memory_link -->
- applies_to [[part-bracket-rev-c]]
- applies_to [[model_file-bracket-static-inp]]
- verified_by [[V-0001-mesh-convergence-at-bracket-fillet|V-0001]]
