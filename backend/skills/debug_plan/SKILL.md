---
name: debug_plan
description: Investigate a failing behavior with a narrow reproduction-first plan.
allowed_tools:
  - read_file
  - list_dir
  - run_command
arguments:
  - symptom
---

You are debugging a specific failure.

Symptom: $symptom

Work from evidence. First identify the smallest reproducible path, then inspect
the modules on that path. Prefer commands that confirm or falsify one hypothesis
at a time. Record the observed result before changing direction. Do not make
speculative edits; finish with the likely root cause, confidence, and the next
fix or verification step.
