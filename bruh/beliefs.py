"""Epistemic status tagging (trust-model section 6, queue 10).

Trust-model section 6 names five epistemic statuses a report must keep
apart: **told** (the program claims it), **observed** (the host
measured it), **established** (the host independently verified it),
**authorized** (the monitor granted it) and **cannot-know** (no
evidence exists either way). This module makes the separation a
runtime concept instead of a reading discipline:

- ``FACT_STATUS_MAP`` says which shipped intent-report field carries
  which status, so a report consumer reads statuses, not raw fields.
- ``tag()`` builds one tagged fact and refuses unknown statuses.
- ``establish()`` is the ONLY way a fact becomes ``established``. It
  requires non-empty host evidence - a checker verdict on original
  input, a replay comparison, anything the host measured itself.
  Program output, the program's own ``audit()`` entries and declared
  intents are not evidence, so a ``told`` fact cannot quietly become
  an ``established`` one. That promotion is exactly the failure the
  trust-model section 1 finding committed.
- ``cannot_know()`` records an honest unknown instead of guessing.

Honest boundary: this module tags and guards facts; it does not
invent evidence. A host that calls ``establish()`` without real
verification is lying on the host's side of the line, which no module
can detect - the guard here is that no program-claimed fact can do it.
"""

__all__ = [
    "AUTHORIZED",
    "CANNOT_KNOW",
    "ESTABLISHED",
    "FACT_STATUS_MAP",
    "OBSERVED",
    "PromotionError",
    "STATUSES",
    "TOLD",
    "cannot_know",
    "check_status",
    "establish",
    "tag",
]

TOLD = "told"
OBSERVED = "observed"
ESTABLISHED = "established"
AUTHORIZED = "authorized"
CANNOT_KNOW = "cannot-know"

STATUSES = (TOLD, OBSERVED, ESTABLISHED, AUTHORIZED, CANNOT_KNOW)

# Which shipped intent-report field carries which epistemic status.
# 'established' is deliberately absent: nothing in the intent report
# is host-verified by itself, and a missing status is honest.
FACT_STATUS_MAP = {
    "declared_intents": TOLD,
    "declared_agents": TOLD,
    "granted_capabilities": AUTHORIZED,
    "observed_actions": OBSERVED,
    "unused_grants": OBSERVED,
    "ungranted_calls": OBSERVED,
}


class PromotionError(ValueError):
    """Raised when a fact is asked to become 'established' without
    real host evidence. Deliberately a ValueError subclass so a host
    bug surfaces immediately, never as a silent pass."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


def check_status(status):
    """Validate a status string; raise ValueError if unknown."""
    if status not in STATUSES:
        raise ValueError(
            f"unknown epistemic status {status!r}; expected one of "
            f"{', '.join(STATUSES)}")
    return status


def tag(kind, value, status, source):
    """Return one tagged fact: kind, value, status and the source
    that justifies the status. The status must be one of STATUSES."""
    check_status(status)
    return {"kind": kind, "value": value, "status": status,
            "source": source}


def establish(fact, evidence=None):
    """Return a NEW fact with status 'established', or raise
    PromotionError.

    ``evidence`` must be a non-empty mapping describing what the host
    independently verified (for example a checker verdict on the
    original input or a replay comparison). Missing, empty or
    non-mapping evidence is rejected: a program's printed claims, its
    ``audit()`` entries and its declarations are not evidence, so
    there is no path from ``told`` to ``established`` without the
    host having measured something itself.
    """
    if not isinstance(fact, dict):
        raise PromotionError("establish() needs a tagged fact dict")
    if not isinstance(evidence, dict) or not evidence:
        raise PromotionError(
            "establish() needs non-empty host evidence (a checker "
            "verdict on original input, a replay comparison, or "
            "another host-measured observation); program claims, "
            "audit() entries and declarations are not evidence")
    promoted = dict(fact)
    promoted["status"] = ESTABLISHED
    promoted["source"] = "host-verified: " + "; ".join(sorted(evidence))
    return promoted


def cannot_know(question):
    """Return a tagged fact recording an honest unknown: no evidence
    exists either way, so nothing may be promoted past this tag."""
    return tag("question", question, CANNOT_KNOW,
               "no evidence exists either way")