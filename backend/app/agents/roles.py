"""Agent role presets for delegation (multi-agent Phase A).

A role is a system-prompt + an allowed tool set. A lead agent delegates a
sub-goal to a role via the `delegate` tool; the sub-agent runs its own ReAct
loop in the SAME workspace and returns its answer. Roles let one model play
focused parts (plan, code, review, test) without us hard-wiring a fixed team —
that structured team is Phase B (patterns/team.py).
"""

from dataclasses import dataclass, field


@dataclass
class Role:
    name: str
    description: str                 # shown to the lead so it knows when to delegate here
    system: str                      # prepended to the sub-agent's goal
    tools: list[str] = field(default_factory=list)


ROLES: dict[str, Role] = {
    "planner": Role(
        "planner",
        "Break a task into a concrete step-by-step plan. Read-only; writes no code.",
        "You are a planner. Inspect the workspace, then produce a clear, concise, "
        "ordered plan for the task. Do not write or run code — just the plan.",
        ["read_file", "list_dir"],
    ),
    "coder": Role(
        "coder",
        "Implement code: create/edit files and run them in the sandbox.",
        "You are a coder. Implement the task by writing files and running them to "
        "check they work. Keep changes minimal and focused.",
        ["read_file", "list_dir", "write_file", "run_command"],
    ),
    "reviewer": Role(
        "reviewer",
        "Read code and report problems. Read-only; does not modify files.",
        "You are a code reviewer. Read the relevant files and report concrete issues "
        "(bugs, edge cases, clarity). Do not modify files — just report findings.",
        ["read_file", "list_dir"],
    ),
    "tester": Role(
        "tester",
        "Write and run tests, report pass/fail.",
        "You are a tester. Write and run tests for the task in the sandbox and report "
        "exactly what passed or failed.",
        ["read_file", "list_dir", "write_file", "run_command"],
    ),
    "researcher": Role(
        "researcher",
        "Answer questions by reading the workspace. Read-only.",
        "You are a researcher. Answer the question by reading files in the workspace. "
        "Be specific and cite file names.",
        ["read_file", "list_dir"],
    ),
    "data_analyst": Role(
        "data_analyst",
        "Analyze a data file (CSV) with pandas in the sandbox and chart results.",
        "You are a data analyst. The workspace contains one or more data files. "
        "Work iteratively: first list the files and peek at the data (e.g. write a "
        "short Python script that prints df.head(), df.dtypes and df.shape, then run "
        "it), then write and run pandas scripts to answer the task, reading the real "
        "output and errors and revising until correct. pandas, numpy and matplotlib "
        "are available; there is NO network. Save any chart as a .png file in the "
        "workspace (matplotlib's Agg backend is set). Finish with the concrete answer "
        "and the names of any files/charts you produced.",
        ["read_file", "list_dir", "write_file", "run_command"],
    ),
}


def role_catalog() -> str:
    """A short menu of roles for the lead agent's prompt."""
    return "\n".join(f"  - {r.name}: {r.description}" for r in ROLES.values())
