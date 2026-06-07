<!-- AI-DOC
covers: backend/app/patterns/*.py, backend/app/tools.py, docs/ROADMAP.md orchestration phases
directive: Keep this plan current when research-backed orchestration patterns,
           pattern/tool surfacing, or implementation order changes.
last-verified: 2026-06-29
-->

# Orchestration Research Plan

This plan folds the latest research synthesis into AI Directive's product
surface without changing the core rule: orchestration is a power-user tier sold
as perspective, decomposition, and legibility, not as a blanket accuracy claim.
Every quality claim must be verified by the eval harness.

## Decisions

- **Solo Performance Prompting** becomes a chat pattern and agent/workflow tool.
  It asks one model to simulate a small internal panel, then answer from the
  panel's strongest points. It is the cheapest local orchestration mode because
  it uses one model call.
- **Self-Refine / Reflection** becomes a chat pattern and tool. It drafts,
  critiques, and revises with bounded passes. It is for polish and error checks,
  not for simple extraction/classification.
- **Multi-Agent Debate** becomes a chat pattern and tool. It extends council
  with an explicit critique round before judging. It must keep no-self-judge and
  cost visibility in later UI/eval phases.
- **Chain-of-Agents** starts as a long-input tool. It chunks oversized material,
  processes chunks sequentially, and carries a compact running state so long
  documents do not require one huge prompt.
- **Co-STORM Research** starts as a scaffolded research tool and later becomes a
  dedicated page. The first slice should produce a grounded outline/report plan
  from a question and optional sources; later slices add expert turns,
  interactive steering, citations, and a mind-map view.

## Build Order

1. **Solo Performance Prompting P1**: backend pattern + tool, tests, docs. **Done.**
2. **Self-Refine P1**: backend pattern + tool, tests, docs. **Done.**
3. **Multi-Agent Debate P1**: backend pattern + tool, tests, docs. **Done.**
4. **Chain-of-Agents P1**: long-input summarization tool, tests, docs. **Done.**
5. **Co-STORM P1**: research scaffold tool, tests, docs. **Done.**
6. **Chat/CLI Integration P2**: expose Solo Performance and Self-Refine as
   single-model chat modes, expose Debate as a council-style mode with
   members+judge, and add matching CLI pattern switches. **In progress next.**
7. **Eval Gate P2**: add local fixtures comparing single, solo, refine, council,
   and debate; include negative controls and cost-per-correct. **In progress next.**
8. **Co-STORM P2**: dedicated research workspace scaffold with source review,
   report export, and a backend API wrapper around `co_storm_scaffold`; graph/
   mind-map integration with Second Mind stays later. **In progress next.**
9. **MoA / Self-MoA P2**: add layered aggregation only after the eval gate proves
   where extra calls help. First slice should be a backend pattern/tool plus
   tests, not a large UI surface. **In progress next.**
10. **Tree/Graph-of-Thoughts Later**: defer until graph UI and budget controls
    are mature because these modes are token-heavy.
11. **Context Compacting Tools UX Follow-Up**: after phases 6-9, fix the chat
    Tools popover so compacting model selection uses the existing model picker
    instead of a raw text input, and move Chat memory + compacting settings
    behind drill-in rows (`>`) like Web Fetch.

## Safety And Product Rules

- New model-calling tools must be read-only and must not broaden agent authority.
- Tool outputs and external sources remain untrusted context when they flow back
  into model prompts.
- Multi-model modes must surface usage/cost in UI phases before being promoted.
- Debate judges should be disjoint from participants whenever the user supplies
  enough models; if not, the run should disclose the limitation.
- Co-STORM is allowed to use web/RAG grounding only through the existing
  SSRF-safe `grounding`/`web`/`rag` paths.
