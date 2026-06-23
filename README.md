# agent-orchestrator

**A production control plane for autonomous Claude agents: cron routines, concurrency and turn caps, budget guardrails, retries with backoff, and human-in-the-loop approvals.**

Spinning up an agent is easy. *Operating* a fleet of them safely is the hard part — and the part that separates a demo from production. Left unsupervised, agents burn through token budgets, stampede your rate limits, loop forever, and take irreversible actions no one approved. `agent-orchestrator` is the layer that keeps that from happening: every run is bounded by concurrency caps, a per-run turn ceiling, and a spend guard; failures retry with backoff; sensitive agents wait for a human to approve; and cron routines drive the whole thing autonomously. The engine is runtime-agnostic — develop and test it fully offline, then drop in the real Claude adapter without changing a line of the orchestration logic.

![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Claude](https://img.shields.io/badge/runtime-Claude-orange)
![AI agents](https://img.shields.io/badge/topic-AI%20agents-purple)

---

## Features

The guardrails come first — they're the reason this exists:

- **Concurrency caps** — per-agent (`max_concurrent_runs`) *and* a global ceiling, so a burst of work queues instead of stampeding your rate limits.
- **Turn caps** — every run is bounded by the agent's `max_turns_per_run`; an agent can't loop forever.
- **Budget admission** — a run only starts if its projected spend keeps the per-agent and global caps satisfied. Spend is recorded after each run.
- **Retries with backoff** — transient failures re-queue with exponential backoff up to `max_attempts`, then fail terminally.
- **Human-in-the-loop approvals** — agents marked `requires_approval` hold their runs in `awaiting_approval` until a human approves or rejects.
- **Cron routines** — a built-in scheduler fires routines on a standard cron schedule (with correct POSIX day-of-month/day-of-week semantics and timezone support).
- **Pluggable runtime** — the engine depends on an `AgentRuntime` protocol. `EchoRuntime` runs everything offline (no API key, no network); `ClaudeRuntime` runs real Claude agents via the Anthropic SDK.
- **Structured JSON logs** — one line per orchestration event (started, succeeded, retried, budget-blocked, approval filed) — never prompts or model output.

---

## Architecture

```
            ┌───────────────┐   fires due routines
            │   Scheduler    │──────────────┐
            │ (cron + tz)    │              │ submit()
            └───────────────┘              ▼
 humans ──approve()/reject()──▶ ┌────────────────────────┐
                                │      Orchestrator       │
 submit() ─────────────────────▶│   tick(): admit + run   │
                                │                         │
                                │  ┌───────────────────┐  │
                                │  │ guardrail gates:   │  │  each run, in order
                                │  │  1 enabled?        │  │
                                │  │  2 concurrency cap │  │  (per-agent + global)
                                │  │  3 budget admit ───┼──┼──▶ BudgetGuard
                                │  │  4 turn cap ───────┼──┼──▶ AgentRuntime
                                │  │  5 retry / approve │  │     (Echo | Claude)
                                │  └───────────────────┘  │
                                └───────────┬─────────────┘
                                            ▼
                                  Store (agents, runs,
                                  routines, approvals)
```

A run flows through the gates in order; failing any gate keeps it queued (or sends it to the approval/retry path) rather than executing it.

---

## Production handling, not a demo

Five patterns pulled straight from the source.

### 1. Budget admission — stop runaway spend at the gate

A run is admitted only if its projected cost keeps both the agent and global caps satisfied. Combined with concurrency caps, this is the lesson learned the hard way: throttles alone don't bound spend, you need a hard ceiling checked *before* the run starts.

```python
# orchestrator.py — inside tick()
if not self.budget.can_spend(
    agent.id, agent.est_run_cost_cents, agent.monthly_budget_cents
):
    logger.warning("budget_blocked", extra={"run": run.id, "agent": agent.id})
    continue
...
self.budget.record(agent.id, outcome.cost_cents)  # actual spend, after the run
```

### 2. Concurrency caps — per-agent and global

The same gate enforces both ceilings, and sets `RUNNING` synchronously so the accounting is correct *within* a single tick — no race where two admissions both think there's room.

```python
# orchestrator.py — inside tick()
if self.store.global_active_count() >= self.settings.global_max_concurrent_runs:
    break
if self.store.active_count(agent.id) >= agent.max_concurrent_runs:
    continue
...
run.status = RunStatus.RUNNING        # accounted immediately
task = asyncio.ensure_future(self._process(run, agent))
```

### 3. Retry with exponential backoff, or terminal failure

One method owns the failure decision: re-queue with growing backoff while attempts remain, otherwise fail terminally.

```python
# orchestrator.py — inside _process()
if run.attempts < run.max_attempts:
    delay = self.settings.retry_base_delay_seconds * (2 ** (run.attempts - 1))
    run.status = RunStatus.QUEUED
    run.next_run_at = now + delay
else:
    run.status = RunStatus.FAILED
```

### 4. Human-in-the-loop approval

Agents marked `requires_approval` never execute on their own — the run is parked behind a typed `Approval` until a human decides.

```python
# orchestrator.py — inside submit()
if agent.requires_approval:
    run.status = RunStatus.AWAITING_APPROVAL
    self.store.put_approval(Approval(id=..., run_id=run.id, agent_id=agent_id, ...))
# ...later: orch.approve(run_id) -> QUEUED (eligible) / orch.reject(run_id) -> CANCELLED
```

### 5. A cron matcher that gets the POSIX rule right

The subtle bit most hand-rolled cron parsers miss: when *both* day-of-month and day-of-week are restricted, a time matches if *either* matches.

```python
# cron.py — inside matches()
dom_ok = when.day in self.days_of_month
dow_ok = cron_dow in self.days_of_week
if self.dom_restricted and self.dow_restricted:
    return dom_ok or dow_ok        # POSIX: either matches
return dom_ok and dow_ok
```

---

## Quickstart

**With [uv](https://docs.astral.sh/uv/) (recommended):**

```bash
git clone https://github.com/tommypj/agent-orchestrator.git
cd agent-orchestrator
uv sync
uv run agent-orchestrator-demo     # offline demo of every guardrail — no API key needed
```

**With pip:**

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e .
agent-orchestrator-demo
```

The demo prints each guardrail in action: the concurrency cap admitting 2 of 5 runs, a 999-turn request capped at 20, three retries then a terminal failure, a budget-blocked run, an approval gate, and a cron routine firing.

---

## Use it with real Claude

Install the optional adapter and set your key, then swap the runtime — nothing else changes:

```bash
pip install 'agent-orchestrator[claude]'
export ANTHROPIC_API_KEY=sk-ant-...
python examples/run_with_claude.py
```

```python
from agent_orchestrator.orchestrator import Orchestrator
from agent_orchestrator.runtime import ClaudeRuntime
from agent_orchestrator.models import Agent

orch = Orchestrator(runtime=ClaudeRuntime())          # Anthropic SDK, adaptive thinking
orch.register_agent(Agent(
    id="researcher", name="Researcher", model="claude-opus-4-8",
    instructions="You are a concise research assistant.",
    max_turns_per_run=4, monthly_budget_cents=100.0,  # at most $1 of spend
))
orch.submit("researcher", "Summarize the tradeoffs of durable queues.")
await orch.run_until_quiet()
```

`ClaudeRuntime` runs a bounded agent loop with adaptive thinking and computes cost from real token usage; the turn cap is enforced inside the loop. The default model is `claude-opus-4-8`.

---

## Concepts & API

| Concept | What it is |
|---|---|
| **`Agent`** | A configured agent + its guardrails: `model`, `instructions`, `max_concurrent_runs`, `max_turns_per_run`, `monthly_budget_cents`, `requires_approval`, `enabled`. |
| **`Orchestrator`** | The engine. `register_agent()`, `submit()`, `approve()`/`reject()`, `tick()` (admit + start eligible runs), `idle()` (await in-flight), `run_until_quiet()`. |
| **`Scheduler`** | Fires routines that are due. `tick(now)` returns the run ids fired; `next_fire(routine_id, after)` previews the next occurrence. |
| **`Routine`** | A cron-scheduled trigger: `cron`, `prompt`, `timezone`, `enabled`. |
| **`AgentRuntime`** | The pluggable execution protocol. `EchoRuntime` (offline) and `ClaudeRuntime` (real) ship in the box. |

The engine is driven by `tick()` / `idle()`, which makes its behavior fully deterministic — the entire test suite drives it without a single sleep-based race.

---

## Configuration

Environment variables prefixed `AGENTORCH_` (see [`.env.example`](.env.example)):

| Variable | Default | Description |
|---|---|---|
| `AGENTORCH_GLOBAL_MAX_CONCURRENT_RUNS` | `8` | Ceiling on simultaneous runs across all agents |
| `AGENTORCH_GLOBAL_MONTHLY_BUDGET_CENTS` | *(unset)* | Global spend cap in cents; unset = no global cap |
| `AGENTORCH_DEFAULT_MAX_ATTEMPTS` | `3` | Attempts incl. the first before a run fails |
| `AGENTORCH_RETRY_BASE_DELAY_SECONDS` | `2.0` | Base delay for exponential retry backoff |
| `AGENTORCH_DEFAULT_MODEL` | `claude-opus-4-8` | Model for agents that don't specify one |
| `AGENTORCH_LOG_LEVEL` | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |

Per-agent caps (`max_concurrent_runs`, `max_turns_per_run`, `monthly_budget_cents`, `requires_approval`) are set on the `Agent` model, not via env.

---

## Testing

```bash
uv run pytest          # 39 tests, fully offline and deterministic
uv run ruff check .    # lint
uv run ruff format .   # format
```

Coverage targets the guardrails directly: the cron matcher (steps, ranges, the POSIX dom/dow rule, timezones, next-fire), the budget guard, both runtimes (incl. `ClaudeRuntime` against a fake Anthropic client), and the orchestrator — per-agent and global concurrency caps, turn-cap propagation, retry-then-terminal-failure, budget admission, and the approve/reject gate.

---

## Design decisions

- **Guardrails are the product.** The hard-won lesson behind this engine: running an agent is trivial; running it *safely at scale* needs concurrency caps, a turn ceiling, a spend guard, and an approval gate working together. Any one alone is insufficient — concurrency without a budget cap still overspends; a budget cap without concurrency still hammers rate limits.
- **`tick()`/`idle()` over a hidden loop.** Driving the engine with explicit, synchronous admission makes every guardrail deterministic to test — no `sleep()`-based flakiness anywhere in the suite. A thin `run_until_quiet()` wraps them for real use.
- **Pluggable runtime, offline by default.** The engine depends on a protocol, not on the network. You can develop, test, and demo the entire control plane with zero API spend, then swap in `ClaudeRuntime`. The real adapter is an *optional* dependency, so the core installs with no Anthropic SDK at all.
- **Estimate to admit, record to account.** Budget admission uses a per-agent estimate (cheap, pre-flight) and records the *actual* cost after the run — mirroring how you'd gate spend before paying it.
- **Cumulative budget ledger (not month-keyed).** For clarity the ledger is cumulative; a production deployment keys it by billing period. The admission logic is identical either way.
- **Cancelling a *running* run is out of scope (v1).** The approval gate cancels *queued* runs cleanly; interrupting an in-flight run would require cooperative cancellation in the runtime. Documented rather than half-built.

---

## License

MIT © Dan Tomescu. See [LICENSE](LICENSE).
