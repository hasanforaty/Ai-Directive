---
name: provider_route_audit
description: Audits model provider routes, duplicate upstream models, and picker metadata.
allowed_tools:
  - read_file
  - list_dir
arguments:
  - provider
---

Audit the provider route for $provider.

Check registry rows, cloud catalog rows, model picker metadata, route tags,
activation policy, and user-facing errors. Verify that same upstream models from
different providers stay separate and that the UI makes route, price, capability,
and privacy tradeoffs visible.

