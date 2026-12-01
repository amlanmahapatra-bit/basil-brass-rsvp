"""Interpretation service. Language understanding lives here; business decisions live in `decide`
and in the services layer. The LLM never decides seating, state or emails."""
from __future__ import annotations
import logging
from dataclasses import dataclass
from pydantic import ValidationError
from .schema import Interpretation
from . import rules
from .dietary import canonical_label

log = logging.getLogger("bb.interpreter")
MAX_PLAUSIBLE_PLUS_ONES = 10


@dataclass
class Decision:
    action: str            # ATTEND | DECLINE | AMBIGUOUS
    reason: str


def sanitize(i: Interpretation) -> Interpretation:
    """Post-validate model output: normalise labels, de-duplicate, enforce internal consistency."""
    seen = {}
    for d in i.dietary_requirements:
        d.label = canonical_label(d.label)
        if d.label in seen:
            prev = seen[d.label]
            prev.persons = None if (prev.persons is None or d.persons is None) else max(prev.persons, d.persons)
        else:
            seen[d.label] = d
    i.dietary_requirements = list(seen.values())
    if i.attendance != "ATTENDING":
        if i.attendance == "DECLINED":
            i.plus_ones = 0
        i.no_dietary_requirements = False
    if i.attendance == "ATTENDING" and (i.plus_ones or 0) > MAX_PLAUSIBLE_PLUS_ONES:
        # implausible party size (typo, joke or prompt-injection attempt): never accept silently
        i.needs_clarification = True
        i.rationale = (i.rationale + f" [plus_ones={i.plus_ones} exceeds plausibility limit {MAX_PLAUSIBLE_PLUS_ONES}]")[:400]
    if i.attendance in ("MAYBE", "UNCLEAR"):
        i.needs_clarification = True
    if i.contradictory:
        i.needs_clarification = True
    return i


def decide(i: Interpretation, threshold: float) -> Decision:
    """Pure business rule: when is a reply actionable? Anything doubtful -> clarification, never a guess."""
    if i.contradictory:
        return Decision("AMBIGUOUS", "contradictory reply")
    if i.needs_clarification:
        return Decision("AMBIGUOUS", "interpreter requested clarification")
    if i.confidence < threshold:
        return Decision("AMBIGUOUS", f"confidence {i.confidence:.2f} below threshold {threshold:.2f}")
    if i.attendance == "ATTENDING":
        return Decision("ATTEND", "clear acceptance")
    if i.attendance == "DECLINED":
        return Decision("DECLINE", "clear decline")
    return Decision("AMBIGUOUS", f"attendance is {i.attendance}")


class Interpreter:
    """Primary (LLM) with deterministic fallback. DNC is the union of both engines (protective)."""

    def __init__(self, llm=None):
        self.llm = llm

    @property
    def name(self) -> str:
        return getattr(self.llm, "name", "rules") if self.llm else "rules"

    def interpret(self, body: str, context: dict | None = None) -> Interpretation:
        base = rules.interpret(body, context)
        if self.llm is None:
            return sanitize(base)
        try:
            out = self.llm.interpret(body, context)
        except (ValidationError, Exception) as exc:  # noqa: BLE001
            log.warning("LLM interpretation failed (%s); using rules fallback", type(exc).__name__)
            base.interpreter = "rules(fallback)"
            base.rationale = (base.rationale + " [LLM unavailable/invalid -> rules fallback]")[:400]
            return sanitize(base)
        if base.do_not_contact and not out.do_not_contact:
            out.do_not_contact = True
            out.rationale = (out.rationale + " [DNC flagged by rules]")[:400]
        return sanitize(out)


def build_interpreter(settings) -> Interpreter:
    if settings.llm_provider == "anthropic":
        try:
            from .llm import AnthropicInterpreter
            return Interpreter(AnthropicInterpreter(settings.anthropic_api_key, settings.anthropic_model))
        except Exception as exc:  # noqa: BLE001
            log.warning("Anthropic interpreter unavailable (%s); using rules", exc)
    return Interpreter(None)
