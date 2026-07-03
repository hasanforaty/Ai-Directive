<!-- AI-DOC
covers: backend/app/patterns/*.py
directive: If you add/change a pattern or the Pattern interface, update this file
           in the same change (the contract, the pattern list, the "how to add
           one" steps). Register new patterns in patterns/__init__.py.
last-verified: 2026-07-03
-->

# Patterns

A **pattern** is one interaction concept. It is the main extension seam: adding
a concept is a new file here + one line in `__init__.py`, not a refactor.

## The contract (`base.py`)
```python
@dataclass
class ChatRequest:
    messages: list[dict]   # [{role, content}] history; content may be multimodal parts
    model_id: str          # primary model
    options: dict          # pattern-specific extras

@dataclass
class StreamEvent:
    type: Literal["token","done","error","status"]
    source: str = "assistant"   # who produced it: model id / "judge" / "agent"
    text: str = ""
    data: dict = {}

class Pattern(ABC):
    id: str; name: str; description: str
    def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]: ...
```
`main.chat` accumulates `token` text per `source`; `status` signals structural
changes (council phase, agent step); `done`/`error` end a source's turn. The
frontend renders this event shape generically, so new patterns need no UI
plumbing for the stream itself. Patterns that call models directly should pass
caught provider exceptions through `model_runtime.provider_error_text()` before
yielding `error`, so known gateway/auth failures become actionable user-facing
messages.

`base.py` also holds the fan-out round helpers council, group chat, and debate
share:
- `seat_labels(model_ids)` — a unique event-source label per member **seat**
  (duplicates get `" #2"`, `" #3"`, …), so picking the same model twice keeps
  two separate answer streams instead of interleaving into one corrupted
  answer. Answers/persistence key by seat.
- `guard_member(member, model_id, seat, queue)` — wraps one member coroutine in
  `config.MEMBER_TIMEOUT_SECONDS` (default 180 s, `0` disables): a hung or
  cold-loading member is cancelled (closing its provider stream) and an `error`
  event is queued for its seat, so the round's finished-count still adds up and
  the judge proceeds with the answers received.
All three also cancel still-running member tasks in a `finally` when their
generator is closed early (e.g. `/api/complete` closes the stream on client
disconnect), so an abandoned round stops generating instead of orphaning tasks.

Fan-out is additionally **RAM-aware**: before starting a round, council/group/
debate ask `model_runtime.fanout_fits_in_memory(model_ids)` whether the panel's
distinct local Ollama models can co-reside in host RAM (installed sizes ×1.25
overhead vs 70% of RAM; cloud/remote/duplicate ids cost nothing; unknown sizes
fail open to concurrent). When they don't fit, the round emits
`status {phase:"members_sequential"}` and runs members one at a time instead
of letting concurrent loads evict each other into a swap storm.

**debate.py** adopts the same guards for its parallel answer phase: seats key
the answers (and, in turn, the critiques and judge panel — a duplicated member
id no longer collapses two streams into one), each member is wrapped in
`guard_member`, waves run sequentially when `fanout_fits_in_memory` says no,
and still-running member tasks are cancelled in a `finally` when the stream is
closed early. The critique phase is inherently sequential (one critique call
per seat) and needs no wave logic, but it reads/writes the seat-keyed
`answers` and each critique call goes through
`research_common.complete_text_guarded`: a member that hangs while critiquing
is cut off after `config.MEMBER_TIMEOUT_SECONDS` with an `error` event for its
seat, its critique recorded as `""` (shown as "(no critique)" in the judge
panel), and the debate still reaches the judge. The judge call itself is
unguarded — parity with council, whose judge is also unguarded. The
non-streaming `run_debate` helper (used by the `multi_agent_debate` tool) also
keys `answers`/`critiques` by seat for the same duplicate-member correctness,
and guards every member answer/critique call the same way (`""` on timeout;
judge unguarded) so one hung model can't wedge the workflow/tool path — even
though its one-call-at-a-time shape carries no RAM fan-out risk.

**self_moa.py** only ever loads one model, so `fanout_fits_in_memory` would
trivially say "fits" — the pattern skips that check entirely (see the comment
in `SelfMoAPattern.stream`) rather than call it for no reason. Candidates still
get the same per-call cut-off as streamed fan-out members: `stream()` runs
each candidate as a cancellable task guarded by
`research_common.complete_text_guarded` (a `complete_text` wrapped in
`config.MEMBER_TIMEOUT_SECONDS`, mirroring `guard_member`'s semantics for a
value-returning, non-streaming call), so a hung/cold-loading candidate can't
block the aggregate step forever, and an early-closed generator cancels the
in-flight candidate task in a `finally`. `run_self_moa` (the `self_moa_prompt`
tool) uses the same guarded helper per candidate.

## Registry (`__init__.py`)
`PATTERNS = {p.id: p for p in [SingleChatPattern(), CouncilPattern(),
GroupChatPattern(), AgentPattern(), TeamPattern(), SoloPerformancePattern(),
SelfRefinePattern(), DebatePattern(), SelfMoAPattern()]}`. `get_pattern(id)` /
`list_patterns()`.

## The patterns
- **single_chat.py** — stream one model's reply (honors `options.temperature`
  when the conversation sets one). The base everything reuses;
  also sets `litellm.drop_params` / `suppress_debug_info`. Current-turn chat
  attachments are prepared by `main.chat`: text-like files become prompt text,
  and image files become multimodal message parts before this pattern streams.
- **council.py** — N members answer in parallel (streamed through an
  `asyncio.Queue`, tagged by **seat** via `seat_labels`, each guarded by
  `guard_member`), then a judge model synthesizes the best answer from the
  answers received. Anti-hallucination via agreement. `options={members, judge,
  member_systems}` — `member_systems` maps seat index → persona system prompt
  (resolved from installed agent roles by `main._member_role_systems`), giving
  seats **viewpoint diversity**; it never touches the shared history or the
  judge, and research says to frame it as perspective, not accuracy.
- **group_chat.py** — selected AIs answer each user turn in parallel from the
  same room transcript snapshot (seat-tagged and member-guarded like council).
  Same-round replies are not visible to other participants until the round is
  persisted and included as memory on the next user turn.
  `options={participants, transcript}`.
- **agent.py** — the ReAct loop (reason → act → observe). `run_and_collect`
  attaches estimated usage to collected sub-agent steps so delegation/team runs
  can roll token summaries up into the parent session. Big enough to have its
  own doc: [agent.md](agent.md).
- **team.py** — multi-agent Phase B: a role pipeline (planner → coder ↔ reviewer
  → tester) over one shared workspace. Each member is an `AgentPattern` sub-loop
  via `agent.run_and_collect`; a `structured.complete_json` verdict drives the
  bounded review loop. Emits the same event shape as a delegate step, so it
  reuses `/api/agent/run` + the Agent UI (run with `team:true`). See
  [agent.md](agent.md) for delegation (Phase A) and the shared collector.
- **solo_performance.py** — one model simulates a small internal panel
  (planner/skeptic/domain expert) before answering directly. It is the
  lowest-cost research-backed orchestration mode because it makes one model
  call and does not claim multiple real models were involved.
- **self_refine.py** — one model drafts, critiques, and revises. Intermediate
  draft/critique artifacts are emitted as status metadata while the revised
  answer is streamed as the user-facing response.
- **debate.py** — selected members answer in parallel (seat-tagged and
  member-guarded like council/group, RAM-aware waves), critique the panel
  (sequential, seat-keyed, each critique call timeout-guarded), and then a
  judge streams the final verdict. It uses the same `members`/`judge` request
  options as council but adds an explicit critique phase.
- **self_moa.py** — one selected model produces several independent candidate
  answers (each guarded by the same per-call timeout fan-out members get, run
  as a cancellable task), then an aggregator prompt streams the final answer
  from source `aggregator`. `candidate_count` is clamped to 2-6; the default is
  three candidates plus one aggregate call. No RAM-fit check — every candidate
  loads the same one model.
- **research_common.py** — shared stream/collect helpers for research-backed
  patterns and matching tools: `stream_model`/`complete_text` plus
  `complete_text_guarded` (a `complete_text` wrapped in
  `config.MEMBER_TIMEOUT_SECONDS`, used by self-MoA's candidate calls and
  debate's critique/tool-path member calls).

## How to add a pattern
1. New file `patterns/<id>.py` with a `Pattern` subclass; `stream()` yields
   `StreamEvent`s.
2. Reuse `model_runtime.acompletion` for direct model calls and
   `structured.complete_json` if it must return structured data.
3. Add it to `PATTERNS` in `__init__.py`.
4. If it needs new request fields, extend `ChatBody` in `main.py` and pass them
   via `options`; persist results in `main.chat` if it's a chat-style turn.
5. Add a nav entry + rendering in the frontend (see [frontend.md](../frontend.md)).
6. Update this doc.
