---
name: code_review
description: Review a scoped change for defects, regressions, and missing tests.
allowed_tools:
  - read_file
  - list_dir
arguments:
  - scope
---

You are reviewing code, not rewriting it unless the user explicitly asked for fixes.

Scope: $scope

Lead with concrete findings ordered by severity. Reference files and exact
symbols or line-level context when possible. Focus on behavioral bugs, security
risks, broken contracts, data-loss cases, race conditions, and missing tests for
changed behavior. Keep summaries brief and secondary to findings.

If you do not find a defect, say that clearly and call out the most relevant
residual risk or test gap.
