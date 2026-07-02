<!-- AI-DOC
covers: .github/dependabot.yml, .github/workflows/*.yml, scripts/setup.sh, scripts/launch.py, docker-compose.yml, backend/pyproject.toml, frontend/package.json
directive: When you add/upgrade a dependency or an external service, update the
           tables here in the same change. Keep version pins + their reasons current.
last-verified: 2026-06-30
-->

# Dependency maintenance

How we install, update, and keep our dependencies healthy. The guiding split:

- **Lockfile-managed libraries** — auto-installed from a lockfile. A fresh clone
  needs **no manual package installs**.
- **External services** — separate processes (not a Python/JS package). These are
  optional and started via Docker Compose profiles.

## Install (fresh clone)

```bash
./scripts/setup.sh        # backend + CLI (uv sync) and frontend (npm install)
```

Everything resolves from the lockfiles, so installs are reproducible. There is
nothing to install by hand.

For a desktop-style first run, `python3 scripts/launch.py` (or double-clicking
`AI Directive.command` on macOS) checks for `uv`/`npm`, installs missing
backend/frontend app dependencies, starts native Ollama if the `ollama` command
is available, starts backend + frontend, and opens the browser. It intentionally
does not require Docker; web search stays disabled unless `AIDIR_SEARXNG_URL` is
already set, `--search-url <url>` points at an existing SearXNG instance, or
`--with-search` starts the bundled SearXNG service through Docker Compose.

## Lockfile-managed libraries

| Area | Manifest | Lockfile | Update command |
|---|---|---|---|
| Backend | `backend/pyproject.toml` | `backend/uv.lock` | `cd backend && uv lock --upgrade && uv sync` |
| CLI | `cli/pyproject.toml` | `cli/uv.lock` | `cd cli && uv lock --upgrade && uv sync` |
| Frontend | `frontend/package.json` | `frontend/package-lock.json` | `cd frontend && npm update` |

Adding a library = add it to the manifest and run the update command (which
refreshes the lockfile); commit both. The next clone gets it automatically.

### Pinned / risk-noted dependencies

| Dependency | Pin | Why |
|---|---|---|
| `langfuse` (backend) | `>=2.60,<3` | LiteLLM's classic `success_callback=["langfuse"]` path targets Langfuse **v2**. v3 needs the OpenTelemetry integration — a separate, larger change. Self-host server must match (`langfuse/langfuse:2`). Also: Langfuse was acquired by ClickHouse (Jan 2026) — watch for roadmap shifts. |
| `litellm` (backend) | `>=1.55` (currently 1.89.2) | The single gateway to every model + the callback seam. Test chat/council after any major bump. |
| `sqlite-vec` (backend) | `>=0.1.6` (currently 0.1.9) | Loadable SQLite extension for in-SQL vector KNN (`rag_vec` vec0 table). Optional at runtime: RAG falls back to the in-Python cosine scan when the extension can't load on a platform, so a broken wheel degrades performance, not correctness. Apache-2.0/MIT dual. |
| `json-repair` (backend) | `>=0.30` (currently 0.61) | Last-resort repair in `structured._extract_json` for small-model JSON breakage (trailing commas, single quotes, Python literals, truncation). Pure-Python, no transitive deps. Safe to bump. |
| `prompt-toolkit` (cli) | `>=3.0` | The REPL substrate (`cli/aidir/repl.py`): line editing, history, completion. **License: BSD-3-Clause** (not MIT/Apache) — permissive and compatible with this project's Apache-2.0; recorded here because it's the one non-MIT/Apache dependency. Same lib Aider uses. |
| `questionary` (cli) | `>=2.0` | Interactive pickers for `/model` and `/panel` (council members + judge). MIT, built on prompt-toolkit. |

## External services

| Service | How it runs | Update | Notes |
|---|---|---|---|
| **Ollama** | Host daemon (brew services) or `ollama` compose service | `brew upgrade ollama` / `docker pull ollama/ollama` | Local-model runtime. Perf env (`OLLAMA_FLASH_ATTENTION`, `OLLAMA_KV_CACHE_TYPE`) is set in `docker-compose.yml` and (host) via `launchctl`. Host model store: `OLLAMA_MODELS`. |
| **Docker sandbox image** | Pulled on first agent run | `docker pull python:3.11-slim` (or your `AIDIR_SANDBOX_IMAGE`) | Confines agent-written code. |
| **Langfuse** (optional) | `docker compose --profile observability up` | `docker pull langfuse/langfuse:2` | Tracing UI at http://localhost:3000. Seeded local-dev keys below. |
| **SearXNG** | `docker compose up`, `./dev.sh`, `scripts/launch.py --with-search`, or an existing URL passed with `scripts/launch.py --search-url` | `docker pull searxng/searxng:latest` | Self-hosted metasearch for the `web_search` tool. Config in `searxng/settings.yml` (JSON format enabled). Compose wires `AIDIR_SEARXNG_URL=http://searxng:8080`; local `./dev.sh` starts it when Docker is available and exports `http://localhost:8888` for the backend process. The no-Docker launcher leaves web search disabled unless a URL is already configured, `--search-url` is used, or `--with-search` starts the bundled service. |

### Web search (SearXNG)

```bash
docker compose up                           # full app: SearXNG starts automatically
./dev.sh                                    # local dev: starts SearXNG when Docker is available
python3 scripts/launch.py --with-search     # desktop launcher + bundled SearXNG
python3 scripts/launch.py --search-url http://localhost:8888
```

When running backend/frontend separately, start the service and set the URL for
the backend shell:

```bash
docker compose up -d searxng
export AIDIR_SEARXNG_URL=http://localhost:8888
```

The `web_search`/`web_fetch` tools are opt-in per chat turn or agent run (Tools
popover, tool picker, or `/tools` in the CLI). `web_fetch` needs no service —
it's SSRF-guarded, size-capped, and timeout'd. Master off-switch:
`AIDIR_WEB_ENABLED=0`; custom search instances can override
`AIDIR_SEARXNG_URL`.

### Turning on observability (Langfuse)

```bash
docker compose --profile observability up        # starts langfuse + its postgres
```

The stack is seeded with fixed **local-dev** keys, so no UI setup is needed. To
make the app send traces, put these in `.env` next to `docker-compose.yml`:

```bash
LANGFUSE_PUBLIC_KEY=pk-lf-local-dev
LANGFUSE_SECRET_KEY=sk-lf-local-dev
# In Docker the app reaches Langfuse at http://langfuse:3000 (the default).
# Running the backend natively instead? Use LANGFUSE_HOST=http://localhost:3000
```

Then open http://localhost:3000 (login `admin@local` / `langfuse-local`) and
watch traces appear as you chat. These keys are **dev-only** — rotate for any
shared/real deployment.

## Continuous integration (`.github/workflows/`)

Two workflows run on every push to `main` and every PR (and Security also runs
weekly to catch new advisories):

- **`ci.yml`** — the **hard gate**: `backend` (`uv sync` → import check →
  `uv run pytest`), `cli` (`uv run pytest`), `frontend` (`npm ci` → `npm run
  build`, i.e. `tsc -b` + vite). Keep these green to merge. (Docker sandbox tests
  auto-skip on the runner.)
- **`security.yml`** — `secrets` (**gitleaks**, full history) and `deps`
  (**pip-audit** on backend + CLI) are **blocking** (baseline is clean).
  `sast` (**Semgrep** `p/python` + `p/security-audit`) and `filesystem`
  (**Trivy** fs, HIGH/CRITICAL) are **report-only** (`continue-on-error: true`)
  until their first findings are triaged — then remove that line to make them
  blocking too.

Caveats: `gitleaks-action` is free for personal/public repos; a GitHub *org*
needs `GITLEAKS_LICENSE` in repo secrets. To run a scan locally:
`cd backend && uv run --with pip-audit pip-audit`, or
`uvx semgrep scan --config p/python --config p/security-audit backend cli`.

## Automated updates

`.github/dependabot.yml` opens grouped update PRs **weekly** for: backend (pip),
CLI (pip), frontend (npm), Docker base images, and **github-actions** (the CI
action pins). Review cadence:

- **Weekly** — merge green Dependabot PRs after CI (`uv run pytest`, `npm run build`).
- **Monthly** — `docker pull` the service/base images; re-run the app smoke test.
- **Quarterly** — revisit the pin table above; attempt to lift a pin (e.g. Langfuse v3).

## Update checklist (paste into a PR)

- [ ] Lockfile(s) refreshed and committed (`uv.lock` / `package-lock.json`)
- [ ] `cd backend && uv run pytest` green
- [ ] `cd frontend && npm run build` green
- [ ] App boots (`/api/health` ok) and a chat streams
- [ ] Pinned-dep table still accurate (reasons + versions)
