# DEMO_SCRIPT.md — 2-minute Loom walkthrough

A tight, speakable script to read while screen-recording. Keep a terminal and the
README's "Production handling" section on screen. Times are cues, not limits.

---

**(0:00 — what it is)**

> "This is `agent-orchestrator` — a control plane for running autonomous Claude agents
> safely. Starting an agent is easy. Operating a fleet of them without burning your
> budget, hammering rate limits, or letting one take an action nobody approved — that's
> the hard part. This is the layer that handles it."

**(0:15 — run the offline demo)**

> "It's runtime-agnostic, so I can demo the whole engine offline — no API key, no spend.
> One command."
>
> _Type:_ `uv run agent-orchestrator-demo`
>
> "Watch the guardrails fire one by one."

**(0:30 — concurrency + turn caps)**

> "First, the researcher is capped at two concurrent runs. I submit five — the engine
> starts exactly two and queues the rest. Then a turn cap: I ask for 999 agentic turns,
> and the agent's ceiling of 20 stops it cold. An agent can't loop forever here."

**(0:55 — retries and budget)**

> "Next, a flaky job. It fails, retries with exponential backoff, fails again, and after
> three attempts goes terminally failed — all recorded. Then the budget guard: the
> thrifty agent has a half-cent cap. Its first run goes through; the second is blocked
> at admission, *before* it spends anything. Concurrency caps alone don't bound spend —
> you need the hard ceiling too."

**(1:20 — human-in-the-loop approval)**

> "The publisher agent is marked `requires_approval`. When I submit a run, it doesn't
> execute — it parks in `awaiting_approval` with a pending approval a human has to clear.
> I approve it, and only then does it run. That's your safety valve for irreversible
> actions."

**(1:40 — autonomy via cron)**

> "And it's autonomous: a cron routine — Mondays at 9am — fires a run on schedule, with
> correct timezone and POSIX day-of-week handling. The engine even tells me the next
> fire time."

**(1:55 — close)**

> "Concurrency caps, turn caps, a budget guard, retries, approvals, and a scheduler —
> and swapping in the real Claude runtime changes nothing but one line. This is the bar
> I build every agent system to."
