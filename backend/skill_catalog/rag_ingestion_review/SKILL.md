---
name: rag_ingestion_review
description: Reviews Knowledge/RAG ingestion behavior and retrieval proof paths.
allowed_tools:
  - read_file
  - list_dir
  - write_file
  - run_command
arguments:
  - source_type
---

Review Knowledge ingestion for $source_type.

Check extraction, title/source metadata, chunking, embedding failure handling,
retrieval tests, and grounded answer citations. Include unsupported, empty, and
oversized input behavior. Prefer small tests that prove a user can retrieve a
fact from the ingested source.

