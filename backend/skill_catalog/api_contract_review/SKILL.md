---
name: api_contract_review
description: Reviews one API surface for backend/frontend/docs drift.
allowed_tools:
  - read_file
  - list_dir
  - write_file
  - run_command
arguments:
  - endpoint
---

Review the API contract for $endpoint.

Check the FastAPI route, request body, response shape, frontend `api.ts` method,
shared TypeScript types, and `docs/API.md`. If tests exist, run the narrowest
test that proves the contract. If the contract is undocumented or compressed
with another route, make it exact and mechanically checkable.

