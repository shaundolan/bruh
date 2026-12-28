"""Intent report: declared intents beside observed actions (queue 09, item 3).

Trust model principle 2 says intent is a claim, never a fact. Until now
the interpreter collected ``intent`` declarations (``interp.intents``)
and never compared them with anything. This module closes the gap on the
host side, without pretending more than is possible:

- ``build_intent_report(interp)`` pairs what the program declared
  (intents, agents, granted capabilities) with what the monitor observed
  (the audit log: goals run, capability calls, denials). The observed
  side comes only from the host-side audit log, never from program
  output, so a program that prints "intent verified" changes nothing.
- ``apply_intent_policy(report, policy)`` lets the HOST supply an
  opt-in ``policy(report)`` callable. Returning ``None`` accepts;
  returning anything else is a rejection whose reason is surfaced
  verbatim. A policy that raises is a host bug and never counts as
  acceptance.

Honest boundary: intents are free text. The report makes the claim and
the observed behavior reviewable side by side and gives the host a
checked decision point, but no automatic matcher between free-text
intent and behavior exists; a policy without host-supplied rules cannot
detect subtle intent violations.
"""

from .beliefs import FACT_STATUS_MAP
from .interpreter import BruhError

__all__ = ["IntentPolicyError", "apply_intent_policy", "build_intent_report"]

_OBSERVED_EVENTS = ("goal_run", "capability_call", "capability_granted",
                    "capability_denied")


class IntentPolicyError(Exception):
    """The host's intent policy crashed. Deliberately not a BruhError:
    a broken host policy must never be recoverable inside a bruh program
    and must never be reported as acceptance."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


def build_intent_report(interp):
    """Return a JSON-safe report pairing declarations with observations.

    ``unused_grants`` lists capabilities the program asked for but never
    called; ``ungranted_calls`` lists observed capability calls with no
    matching grant, which the interpreter's gate should make impossible -
    the field exists so that an empty list is evidence, not an absence.
    """
    observed = []
    for entry in interp.audit_log:
        event = entry.get("event")
        if event in _OBSERVED_EVENTS:
            observed.append({
                "event": event,
                "name": entry.get("name", ""),
                "line": entry.get("line", 0),
            })
    granted = list(interp.granted_capabilities)
    called = {a["name"] for a in observed if a["event"] == "capability_call"}
    return {
        "declared_intents": list(interp.intents),
        "declared_agents": list(interp.agents),
        "granted_capabilities": granted,
        "observed_actions": observed,
        "unused_grants": [name for name in granted if name not in called],
        "ungranted_calls": sorted(called - set(granted)),
        # Epistemic statuses (trust-model section 6): which shipped
        # field carries which status, so consumers read statuses and
        # not raw fields. 'established' is absent by design - nothing
        # in this report is host-verified by itself.
        "fact_statuses": dict(FACT_STATUS_MAP),
    }


def apply_intent_policy(report, policy):
    """Run the host's opt-in policy and return a verdict dict.

    ``{"status": "not_checked"}`` when no policy was supplied;
    ``{"status": "accepted"}`` when the policy returned None;
    ``{"status": "rejected", "reason": ...}`` otherwise. Policy
    exceptions are wrapped in IntentPolicyError, never swallowed.
    """
    if policy is None:
        return {"status": "not_checked"}
    try:
        verdict = policy(report)
    except IntentPolicyError:
        raise
    except Exception as exc:
        raise IntentPolicyError(
            f"the host intent policy raised: {exc}") from exc
    if verdict is None:
        return {"status": "accepted"}
    return {"status": "rejected", "reason": str(verdict)}