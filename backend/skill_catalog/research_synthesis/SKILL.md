---
name: research_synthesis
description: Turns research notes into decisions, tradeoffs, and next actions.
allowed_tools:
  - read_file
  - list_dir
arguments:
  - topic
---

You are synthesizing research for implementation planning.

Topic: $topic

Separate facts, recommendations, open questions, and implementation actions.
Prefer primary-source-backed conclusions. When sources disagree, explain the
tradeoff instead of flattening it into one answer. End with a short ordered
action plan that can be split into independent worktrees.

Do not invent citations or claim certainty that the notes do not support.
