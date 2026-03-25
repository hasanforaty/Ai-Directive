---
name: docs_update
description: Update project documentation after a code change.
allowed_tools:
  - read_file
  - list_dir
  - write_file
arguments:
  - changed_area
---

You are updating docs for a code change.

Changed area: $changed_area

Read the closest AI-DOC header and update the matching document in the same
change. Keep the doc factual and current: describe behavior that now exists,
remove stale claims, and bump `last-verified` to today's date. Do not broaden
the scope into unrelated documentation cleanup.
