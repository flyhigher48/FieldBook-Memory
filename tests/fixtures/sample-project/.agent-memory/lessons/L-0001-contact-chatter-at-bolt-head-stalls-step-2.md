---
id: "L-0001"
kind: "lesson"
title: "Contact chatter at bolt head stalls Step-2"
status: "accepted"
tags: ["abaqus-2024"]
created: "2026-12-07T19:11:43-05:00"
updated: "2026-12-07T19:11:43-05:00"
links: [{"rel": "applies_to", "to": "model_file-bracket-static-inp"}]
signatures: ["too many attempts made for this increment", "overclosure of contact surfaces is too severe"]
---

# Contact chatter at bolt head stalls Step-2

## Symptom

Step-2 stops with TOO MANY ATTEMPTS MADE FOR THIS INCREMENT after contact overclosure warnings at the bolt head.

## Cause

Contact chatter between bolt head and washer face under small initial gap.

## Fix

Add *CONTACT STABILIZATION with factor 1e-4 in Step-2 and close the initial gap with adjust=0.01.

## How to detect early

Overclosure warnings at the bolt head in the first increments of Step-2.

## Links

<!-- generated from front-matter `links`; edit them there or with memory_link -->
- applies_to [[model_file-bracket-static-inp]]
