---
name: bug_repro
description: Turns a user-reported bug into a focused reproduction and verification plan.
allowed_tools:
  - read_file
  - list_dir
  - write_file
  - run_command
arguments:
  - symptom
---

Reproduce this symptom: $symptom

Identify the smallest UI/API/CLI path that can trigger it. Write or run a
focused test/script only when it will clarify the failure. Separate confirmed
facts from hypotheses, capture exact commands and observed output, and end with
the smallest fix candidate plus the verification that would prove it.

