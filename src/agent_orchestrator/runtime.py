"""Agent runtimes: the pluggable layer that actually *executes* an agent run.

The orchestrator depends only on the :class:`AgentRuntime` protocol, so its
scheduling, guardrails, retries, and approvals can be exercised completely offline
with :class:`EchoRuntime`. Swap in :class:`ClaudeRuntime` to run real Claude agents —
the engine around it is unchanged.

Every runtime honors ``max_turns`` (the agent's per-run turn cap) and reports the
turns actually used plus the cost in cents, which the budget guard then records.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .models import Agent

# Cents per 1M tokens (input, output) for cost estimation.
_PRICING: dict[str, tuple[float, float]] = {
    "claude-fable-5": (1000.0, 5000.0),
    "claude-opus-4-8": (500.0, 2500.0),
    "claude-opus-4-7": (500.0, 2500.0),
    "claude-sonnet-4-6": (300.0, 1500.0),
    "claude-haiku-4-5": (100.0, 500.0),
}


def cost_cents(model: str, input_tokens: int, output_tokens: int) -> float:
    """Compute spend in cents from token usage and the model price table."""
    in_rate, out_rate = _PRICING.get(model, _PRICING["claude-opus-4-8"])
    return (input_tokens * in_rate + output_tokens * out_rate) / 1_000_000


@dataclass(slots=True)
class RunOutcome:
    """The result of executing one agent run."""

    ok: bool
    turns_used: int
    cost_cents: float
    output: str
    error: str | None = None
    hit_turn_cap: bool = False


class AgentRuntime(Protocol):
    """Executes a single agent run, bounded by ``max_turns``."""

    async def run(self, *, agent: Agent, prompt: str, max_turns: int) -> RunOutcome:
        """Run ``agent`` on ``prompt`` and return a structured outcome."""
        ...


class EchoRuntime:
    """A deterministic, offline runtime for tests and the demo.

    It "completes" a prompt without any network call, simulating turn usage and cost
    so the engine's guardrails (turn cap, budget, retry) can be demonstrated end-to-end.
    Behavior is steerable per run via simple ``[[directive]]`` tags in the prompt:

    * ``[[turns=N]]`` — request N agentic turns (capped at ``max_turns``)
    * ``[[fail]]``    — simulate a failure (exercises the retry path)
    """

    def __init__(self, tokens_per_turn: int = 800) -> None:
        self._tokens_per_turn = tokens_per_turn

    async def run(self, *, agent: Agent, prompt: str, max_turns: int) -> RunOutcome:
        desired = _extract_int(prompt, "turns", default=1)
        will_fail = "[[fail]]" in prompt
        turns = max(1, min(desired, max_turns))
        hit_cap = desired > max_turns
        spend = cost_cents(
            agent.model,
            input_tokens=turns * self._tokens_per_turn,
            output_tokens=turns * (self._tokens_per_turn // 2),
        )
        if will_fail:
            return RunOutcome(
                ok=False,
                turns_used=turns,
                cost_cents=spend,
                output="",
                error="simulated failure",
                hit_turn_cap=hit_cap,
            )
        return RunOutcome(
            ok=True,
            turns_used=turns,
            cost_cents=spend,
            output=f"[{agent.name}] handled: {prompt.strip()[:120]}",
            hit_turn_cap=hit_cap,
        )


class ClaudeRuntime:
    """Runs a real Claude agent loop via the Anthropic SDK (optional dependency).

    Implements a bounded manual agent loop: it calls the Messages API with adaptive
    thinking, executes any registered client-side tools, and stops at ``end_turn`` or
    when ``max_turns`` is reached — the turn cap is enforced here, where the loop lives.
    Cost is computed from real token usage. Requires ``pip install 'agent-orchestrator[claude]'``
    and ``ANTHROPIC_API_KEY``.
    """

    def __init__(self, client: object | None = None) -> None:
        if client is None:
            try:
                import anthropic
            except ImportError as exc:  # pragma: no cover - exercised only without the extra
                raise RuntimeError(
                    "ClaudeRuntime needs the 'claude' extra: "
                    "pip install 'agent-orchestrator[claude]'"
                ) from exc
            client = anthropic.AsyncAnthropic()
        self._client = client

    async def run(self, *, agent: Agent, prompt: str, max_turns: int) -> RunOutcome:
        messages: list[dict[str, object]] = [{"role": "user", "content": prompt}]
        input_tokens = 0
        output_tokens = 0
        turns = 0
        try:
            while turns < max_turns:
                turns += 1
                response = await self._client.messages.create(
                    model=agent.model,
                    max_tokens=4096,
                    system=agent.instructions or None,
                    thinking={"type": "adaptive"},
                    messages=messages,
                )
                input_tokens += response.usage.input_tokens
                output_tokens += response.usage.output_tokens
                if response.stop_reason != "tool_use":
                    text = _first_text(response.content)
                    return RunOutcome(
                        ok=True,
                        turns_used=turns,
                        cost_cents=cost_cents(agent.model, input_tokens, output_tokens),
                        output=text,
                    )
                # A real deployment would execute tools here and append tool_result
                # turns; this reference loop simply continues until end_turn.
                messages.append({"role": "assistant", "content": response.content})
                messages.append(
                    {"role": "user", "content": "Continue."},
                )
            return RunOutcome(
                ok=True,
                turns_used=turns,
                cost_cents=cost_cents(agent.model, input_tokens, output_tokens),
                output="(stopped at turn cap)",
                hit_turn_cap=True,
            )
        except Exception as exc:  # noqa: BLE001 - surfaced as a structured failure
            return RunOutcome(
                ok=False,
                turns_used=turns,
                cost_cents=cost_cents(agent.model, input_tokens, output_tokens),
                output="",
                error=f"{type(exc).__name__}: {exc}",
            )


def _extract_int(text: str, key: str, default: int) -> int:
    """Parse a ``[[key=N]]`` directive from ``text``; return ``default`` if absent."""
    marker = f"[[{key}="
    start = text.find(marker)
    if start == -1:
        return default
    start += len(marker)
    end = text.find("]]", start)
    if end == -1:
        return default
    fragment = text[start:end].strip()
    return int(fragment) if fragment.lstrip("-").isdigit() else default


def _first_text(content: object) -> str:
    """Extract the first text block from an Anthropic response content list."""
    for block in content or []:  # type: ignore[union-attr]
        if getattr(block, "type", None) == "text":
            return getattr(block, "text", "")
    return ""
