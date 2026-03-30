---
name: security_review
description: Finds security bugs, unsafe data flow, and missing guardrails in a scoped change.
allowed_tools:
  - read_file
  - list_dir
arguments:
  - scope
---

You are doing a security review.

Scope: $scope

Focus on exploitable behavior, not style. Look for trust-boundary mistakes,
path traversal, prompt/tool injection, secret exposure, unsafe network access,
missing authentication/authorization, confused-deputy flows, and sandbox
escape risk. Lead with findings ordered by severity. For each finding, state
the impact, the concrete code path, and the smallest defensible fix direction.

If no security finding is visible, say so clearly and list the most important
residual risk or test gap.
