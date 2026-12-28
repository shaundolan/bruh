"""Versioned JSON checkpoints for experiment handoff (queue item 06).

A checkpoint is a bounded, host-authored claim about a finished (or
partially finished) experiment: it records run identity, revisions of the
program and fixture, checker and policy versions, the ordered completed
attempts with their evidence, the remaining attempt allowance, the pending
action and the next eligible strategies. Live interpreter frames,
credentials and implicit permissions are never part of a checkpoint -
everything here comes from the already-bounded experiment report.

Trust model: a checkpoint imported from another process is a *claim*.
``validate_checkpoint`` checks its schema and, when the host supplies the
current inputs, that program/fixture revisions and checker/policy versions
still match. ``resume_experiment`` additionally re-runs a recorded verified
result through the current checker before anything may commit. Stale or
inconsistent checkpoints are rejected with reasons and a restart path; they
can never commit.

This module is a host API (``from bruh.checkpoints import ...``), not part
of the CLI or the agent protocol. Zero third-party dependencies: stdlib
only (hashlib, json).
"""

import hashlib
import json

__all__ = [
    "CHECKPOINT_VERSION",
    "revision",
    "normalize_attempt",
    "compare_attempts",
    "make_checkpoint",
    "validate_checkpoint",
    "resume_experiment",
]

#: Schema version of the checkpoint format itself. Bump on any incompatible
#: change to the fields below; ``validate_checkpoint`` rejects other values.
CHECKPOINT_VERSION = 1
_COMPARISON_VERSION = 2

#: Fields excluded from replay comparisons: volatile, host-environment data
#: that must never influence whether two runs count as the same observation.
_VOLATILE_FIELDS = ("timestamp", "pid", "host")

_REQUIRED_KEYS = (
    "schema", "run_id", "program_revision", "fixture_revision",
    "checker_version", "policy_version", "manifest", "attempts", "outcome",
    "verified", "pending_action", "budget",
)

_PENDING_ACTIONS = ("commit", "continue", "ask_human", "restart")

_RESTART_PATH = (
    "restart path: rerun the experiment from the beginning; a stale or "
    "inconsistent checkpoint can never commit")


def revision(data):
    """Stable content hash (sha256 hex digest) of JSON-serializable data.

    Canonical form: sorted keys, compact separators. The same logical value
    always hashes identically regardless of key order or whitespace.
    """
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _copy(value):
    """Independent, JSON-safe copy (also rejects non-serializable data)."""
    return json.loads(json.dumps(value))


def normalize_attempt(rec):
    """A replay-safe copy of one attempt record.

    Strips volatile fields (timestamps, process ids, host names) so the
    same observation recorded in two processes compares equal. The copy is
    fully independent: mutating the original never changes the normalized
    record and vice versa.
    """
    if not isinstance(rec, dict):
        raise ValueError("attempt records must be JSON objects")
    copy = _copy(rec)
    for field in _VOLATILE_FIELDS:
        copy.pop(field, None)
    return copy


ATTEMPT_FIELDS_ADDED_LATER = ("assumption_belief", "belief")


def legacy_tolerated_fields(recorded, replayed):
    """Additive fields the recorded side predates and the replay side carries.

    A checkpoint written before a field existed honestly lacks it; that
    absence is not drift. These are the only absences
    ``compare_attempts`` may ignore under ``tolerate_legacy_additive``,
    and callers should report them explicitly rather than treating the
    comparison as silent agreement.
    """
    a = normalize_attempt(recorded)
    b = normalize_attempt(replayed)
    return sorted(key for key in ATTEMPT_FIELDS_ADDED_LATER
                  if key not in a and key in b)


def compare_attempts(recorded, replayed, tolerate_legacy_additive=False):
    """Field names on which two attempt records differ after normalization.

    Returns an empty list when the two records are the same observation
    (order, verdict and value included). Volatile fields are ignored.
    When ``tolerate_legacy_additive`` is true, additive fields the
    recorded side predates (see ``legacy_tolerated_fields``) are not
    reported - but value drift on any field the recorded side does
    carry is still reported, so tolerance can never hide a real
    disagreement.
    """
    a = normalize_attempt(recorded)
    b = normalize_attempt(replayed)
    tolerated = (set(legacy_tolerated_fields(recorded, replayed))
                 if tolerate_legacy_additive else set())

    def canon(value):
        return json.dumps(value, sort_keys=True, separators=(",", ":"))

    return sorted(key for key in set(a) | set(b)
                  if key not in tolerated
                  and canon(a.get(key)) != canon(b.get(key)))


def make_checkpoint(run_id, source, fixture, manifest, report,
                    checker_version=1, policy_version=1):
    """Export a bounded checkpoint from a completed run_experiment report.

    ``source`` must be the exact program text the experiment ran; the
    checkpoint stores only its revision hash, never the text or the fixture
    content - trusted inputs come from the host at resume time. ``report``
    is the dict returned by ``run_experiment``.
    """
    from .experiments import candidate_order

    if not isinstance(run_id, str) or not run_id:
        raise ValueError("run_id must be a non-empty string")
    if not isinstance(source, str):
        raise ValueError("source must be the program text (a string)")
    if not isinstance(manifest, dict) or not isinstance(report, dict):
        raise ValueError("manifest and report must be dicts")
    candidates = manifest.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("manifest must carry the experiment 'candidates'")
    limit = manifest.get("attempt_limit", len(candidates))
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("manifest 'attempt_limit' must be an integer >= 1")

    attempts = report.get("attempts", [])
    tried = [rec.get("candidate") for rec in attempts
             if isinstance(rec, dict)]
    next_eligible = [cand["name"] for _, cand in candidate_order(candidates)
                     if cand.get("name") not in tried]
    used = report.get("cost", {}).get("attempts_used", len(attempts))
    outcome = report.get("outcome", "exhausted")
    problem = report.get("problem")
    pending = {"verified": "commit",
               "unresolved": "ask_human",
               "invalid_input": "restart"}.get(outcome, "continue")
    # A spent run is terminal, not silently resumable: no allowance and no
    # verified result means a human must decide the next move.
    if pending == "continue" and max(0, limit - used) == 0:
        pending = "ask_human"
        problem = problem or (
            "every attempt is spent and no candidate verified; a human "
            "must decide the next move")

    extra = {}
    if "mode" in report:
        extra = {"mode": report["mode"], "selected": report["selected"],
                 "complete": report["complete"],
                 "modules_revision": report["modules_revision"]}
        if report["complete"] and not report["verified"]:
            pending = "ask_human"
            problem = report["problem"] or "comparison finished without a selection"
        elif outcome == "exhausted":
            problem = "attempt limit reached before comparison finished"

    return {
        **extra,
        "schema": _COMPARISON_VERSION if extra else CHECKPOINT_VERSION,
        "run_id": run_id,
        "program_revision": revision(source),
        "fixture_revision": revision(fixture),
        "checker_version": checker_version,
        "policy_version": policy_version,
        "manifest": _copy(manifest),
        "outcome": outcome,
        "verified": bool(report.get("verified")),
        "value": report.get("value"),
        "problem": problem,
        "pending_action": pending,
        "attempts": [normalize_attempt(rec) for rec in attempts],
        "effect_proposal": (_copy(report["effect_proposal"])
                            if report.get("effect_proposal") else None),
        "next_eligible": next_eligible,
        "budget": {
            "attempt_limit": limit,
            "attempts_used": used,
            "attempts_remaining": max(0, limit - used),
            "budget_used_total": report.get("cost", {}).get(
                "budget_used_total", 0),
        },
    }


def validate_checkpoint(checkpoint, source=None, fixture=None,
                        checker_version=None, policy_version=None):
    """Reasons why this checkpoint must not be trusted, as a list of strings.

    An empty list means: schema valid, and (for whichever current inputs the
    host supplied) revisions and versions match. Arguments left as None are
    not checked - but an imported checkpoint is still only a claim until
    ``resume_experiment`` rechecks its recorded result.
    """
    if not isinstance(checkpoint, dict):
        return ["checkpoint must be a JSON object"]
    reasons = []
    schema = checkpoint.get("schema")
    if schema == _COMPARISON_VERSION:
        if checkpoint.get("mode") not in ("evaluate_all", "best_verified"):
            return ["comparison schema requires a comparison mode"]
    elif schema != CHECKPOINT_VERSION or isinstance(schema, bool):
        return [f"unsupported checkpoint schema {schema!r}"]
    missing = [key for key in _REQUIRED_KEYS if key not in checkpoint]
    if missing:
        return ["checkpoint missing required keys: " + ", ".join(missing)]

    if source is not None and checkpoint["program_revision"] != revision(source):
        reasons.append("program revision mismatch: the source changed since "
                       "this checkpoint was recorded")
    if fixture is not None and \
            checkpoint["fixture_revision"] != revision(fixture):
        reasons.append("fixture revision mismatch: the fixture changed since "
                       "this checkpoint was recorded")
    if checker_version is not None and \
            checkpoint["checker_version"] != checker_version:
        reasons.append(f"checker version mismatch: checkpoint records "
                       f"{checkpoint['checker_version']!r}, host now uses "
                       f"{checker_version!r}")
    if policy_version is not None and \
            checkpoint["policy_version"] != policy_version:
        reasons.append(f"policy version mismatch: checkpoint records "
                       f"{checkpoint['policy_version']!r}, host now uses "
                       f"{policy_version!r}")

    attempts = checkpoint["attempts"]
    if not isinstance(attempts, list) or \
            any(not isinstance(a, dict) for a in attempts):
        reasons.append("attempts must be a list of JSON objects")
    else:
        for index, rec in enumerate(attempts):
            for key in ("candidate", "fn", "status"):
                if key not in rec:
                    reasons.append(f"attempt {index}: missing {key!r}")

    budget = checkpoint["budget"]
    used = None
    if not isinstance(budget, dict):
        reasons.append("budget must be a JSON object")
    else:
        limit = budget.get("attempt_limit")
        used = budget.get("attempts_used")
        remaining = budget.get("attempts_remaining")
        ints = (limit, used, remaining)
        if any(isinstance(v, bool) or not isinstance(v, int) for v in ints):
            reasons.append("budget fields must be integers")
        elif remaining != max(0, limit - used) or used > limit or used < 0:
            reasons.append("budget is internally inconsistent: "
                           "attempts_used/attempts_remaining/attempt_limit "
                           "disagree")
        if isinstance(attempts, list) and isinstance(used, int) and \
                len(attempts) != used:
            reasons.append("attempt count does not match budget "
                           "attempts_used")

    # The manifest governs the attempt allowance: a budget that claims more
    # attempts than the manifest allows is tampering or an authoring bug,
    # never a wider allowance.
    manifest = checkpoint["manifest"]
    if isinstance(manifest, dict) and isinstance(budget, dict):
        candidates = manifest.get("candidates")
        expected = manifest.get(
            "attempt_limit",
            len(candidates) if isinstance(candidates, list) else None)
        claimed = budget.get("attempt_limit")
        if isinstance(expected, int) and not isinstance(expected, bool) and \
                isinstance(claimed, int) and not isinstance(claimed, bool) and \
                claimed != expected:
            reasons.append(
                f"checkpoint allowance disagrees with the manifest: budget "
                f"records attempt_limit {claimed} but the manifest allows "
                f"{expected}; the manifest governs")

    if checkpoint.get("pending_action") not in _PENDING_ACTIONS:
        reasons.append(f"unknown pending action "
                       f"{checkpoint.get('pending_action')!r}")
    return reasons


def _outcome_from(attempts, verified, default="exhausted"):
    """Same precedence as run_experiment: verified > rejected > blocked."""
    if verified:
        return "verified"
    statuses = [rec.get("status") for rec in attempts]
    if "rejected" in statuses:
        return "rejected"
    if "blocked" in statuses:
        return "blocked"
    return default


def resume_experiment(checkpoint, source, fixture, checker,
                      max_budget=10000, registry=None, input_validator=None,
                      conflict_check=None, checker_version=1,
                      policy_version=1, *, mode="first_verified", scorer=None,
                      expected_revision=None, modules=None):
    """Continue a recorded experiment in a fresh process.

    The checkpoint is treated as a claim: its schema, the program and
    fixture revisions and the checker/policy versions must all validate
    against the current trusted inputs before anything runs, and the host
    input contract (validator and conflict question) is screened against
    the CURRENT fixture on both the continue and commit-recheck paths -
    invalid input or ambiguity ends resume with a precise reason, zero new
    candidates and no proposed effect. Already-tried candidates are skipped
    (no replayed rejected work), the allowance is bound to the manifest,
    and a recorded verified result is re-run through the current checker
    before it may commit; recheck events are recorded as verification,
    never as new strategy attempts. Returns a dict with 'ok', 'reasons',
    'restart' and 'report'; a stale or inconsistent checkpoint gets reasons
    plus the restart path and never a report. For comparisons supply the
    original mode, scorer and modules, plus expected_revision saved by
    the host when exporting the checkpoint.
    """
    from .experiments import (_check_mode, _check_value, _evaluate, _score,
                              _run_candidate, ExperimentError,
                              _screen_inputs, _validate_manifest,
                              candidate_order)

    reasons = validate_checkpoint(checkpoint, source=source, fixture=fixture,
                                  checker_version=checker_version,
                                  policy_version=policy_version)
    if not reasons and mode != checkpoint.get("mode", "first_verified"):
        reasons.append("host mode differs from checkpoint")
    if not reasons and mode != "first_verified":
        if checkpoint["schema"] != _COMPARISON_VERSION:
            reasons.append("comparison schema mismatch")
        if checkpoint.get("modules_revision") != revision(modules or {}):
            reasons.append("module revision mismatch")
        if fixture is None and checkpoint["fixture_revision"] != revision(None):
            reasons.append("fixture revision mismatch")
    if not reasons and (mode != "first_verified" or expected_revision is not None):
        if expected_revision != revision(checkpoint):
            reasons.append("comparison requires the host's saved checkpoint revision")
    if reasons:
        return {"ok": False, "reasons": reasons,
                "restart": _RESTART_PATH, "report": None}

    try:
        candidates, limit, effect = _validate_manifest(checkpoint["manifest"])
    except ExperimentError as exc:
        return {"ok": False,
                "reasons": [f"manifest embedded in the checkpoint is "
                            f"invalid: {exc}"],
                "restart": _RESTART_PATH, "report": None}
    _check_mode(mode, scorer, registry)
    if not callable(checker):
        raise ExperimentError("checker must be a host callable")
    if input_validator is not None and not callable(input_validator):
        raise ExperimentError("input_validator must be a callable or None")
    if conflict_check is not None and not callable(conflict_check):
        raise ExperimentError("conflict_check must be a callable or None")

    pending = checkpoint.get("pending_action")
    if pending in ("ask_human", "restart"):
        question = checkpoint.get("problem") or "no question recorded"
        return {"ok": False,
                "reasons": [f"checkpoint pending action {pending!r} cannot "
                            f"be resumed automatically: {question}"],
                "restart": "resolve the open question, then rerun the "
                           "experiment from the beginning",
                "report": None}

    # Re-screen the CURRENT trusted inputs against the same contract
    # run_experiment enforces (shared helper): invalid input or ambiguity
    # ends resume before any candidate runs, on both paths below.
    problem, kind = _screen_inputs(fixture, input_validator, conflict_check)
    if problem:
        return {"ok": False,
                "reasons": [f"current input fails the host input contract "
                            f"({kind}): {problem}"],
                "restart": _RESTART_PATH, "report": None}

    by_name = {cand["name"]: cand for cand in candidates}
    tried = [rec["candidate"] for rec in checkpoint["attempts"]]
    attempts = [_copy(rec) for rec in checkpoint["attempts"]]
    budget = checkpoint["budget"]
    report = {
        "outcome": checkpoint["outcome"],
        "verified": False,
        "value": None,
        "value_type": None,
        "problem": None,
        "attempts": attempts,
        "verification": [],
        "effect_proposal": (_copy(checkpoint["effect_proposal"])
                            if checkpoint.get("effect_proposal") else None),
        "cost": {"attempts_used": budget["attempts_used"],
                 "budget_used_total": budget.get("budget_used_total", 0)},
        "resumed": True,
        "rechecked": False,
    }

    if mode != "first_verified":
        # Only a pinned host record can supply the completed prefix. Never
        # inherit its proposed effect or assume the last pass was the winner.
        ordered = candidate_order(candidates)
        if tried != [cand["name"] for _, cand in ordered[:len(tried)]]:
            return {"ok": False, "reasons": ["invalid comparison attempt order"],
                    "restart": _RESTART_PATH, "report": None}
        # Check policy drift before mixing fresh and recorded observations.
        for old in attempts:
            if old["evidence"]["cost"]["limit"] != max_budget:
                return {"ok": False, "reasons": ["trial budget changed"],
                        "restart": _RESTART_PATH, "report": None}
            if old["status"] == "blocked":
                continue
            verdict = _check_value(checker, fixture, old["value"],
                                   old["candidate"], comparison=True)
            current = dict(old)
            if verdict and scorer is not None:
                _score(current, scorer, fixture)
            if verdict != old["verdict"] or compare_attempts(old, current):
                return {"ok": False, "reasons": ["checker or score changed"],
                        "restart": _RESTART_PATH, "report": None}
        report.update(mode=mode, selected=None, complete=False, effect_proposal=None,
                      modules_revision=checkpoint["modules_revision"])
        _evaluate(report, candidates, limit, effect, source, fixture, checker,
                  max_budget, modules, None, None, mode, scorer)
        # Both prior values and new trials go through the checker unless blocked.
        report["rechecked"] = any(rec["verdict"] is not None for rec in attempts)
        name = report["selected"]
        if name in tried:
            original = attempts[tried.index(name)]
            rec = _run_candidate(source, by_name[name], fixture, checker,
                                 max_budget, modules, None, comparison=True)
            _score(rec, scorer, fixture)
            if compare_attempts(original, rec):
                return {"ok": False, "reasons": ["selected candidate changed on recheck"],
                        "restart": _RESTART_PATH, "report": None}
            report["verification"].append(rec)
            report["cost"]["budget_used_total"] += rec["evidence"]["cost"]["used"]
        return {"ok": True, "reasons": [], "restart": None, "report": report}

    if pending == "commit":
        # Recheck the recorded result before anything may commit. The stored
        # value is a claim; only a fresh run through the current checker
        # counts. The recheck attempt is recorded too.
        verified_names = [rec["candidate"] for rec in attempts
                          if rec.get("status") == "verified"]
        if not verified_names or verified_names[-1] not in by_name:
            return {"ok": False,
                    "reasons": ["checkpoint claims a verified result but no "
                                "verified attempt names a manifest candidate"],
                    "restart": _RESTART_PATH, "report": None}
        name = verified_names[-1]
        rec = _run_candidate(source, by_name[name], fixture, checker,
                             max_budget, modules, registry)
        # A recheck is verification work, not a new strategy attempt: it
        # gets its own record so attempt counts stay honest and the
        # report can be checkpointed again.
        report["verification"] = [rec]
        cost = rec["evidence"]["cost"]
        if cost:
            report["cost"]["budget_used_total"] += cost["used"]
        if rec["status"] != "verified":
            detail = rec.get("error") or "the checker rejected the result"
            return {"ok": False,
                    "reasons": [f"recheck before commit failed for candidate "
                                f"{name!r}: {detail}"],
                    "restart": _RESTART_PATH, "report": None}
        report.update({"outcome": "verified", "verified": True,
                       "value": rec["value"], "value_type": rec["value_type"],
                       "effect_proposal": _copy(effect) if effect else None,
                       "rechecked": True})
        return {"ok": True, "reasons": [], "restart": None, "report": report}

    # Continue: try untried candidates within the remaining allowance,
    # bound by BOTH the recorded budget and the manifest's attempt limit.
    allowance = min(budget["attempts_remaining"],
                    max(0, limit - len(checkpoint["attempts"])))
    spent = 0
    for _, cand in candidate_order(candidates):
        if spent >= allowance:
            break
        if cand["name"] in tried:
            continue
        spent += 1
        rec = _run_candidate(source, cand, fixture, checker,
                             max_budget, modules, registry)
        report["attempts"].append(rec)
        cost = rec["evidence"]["cost"]
        if cost:
            report["cost"]["budget_used_total"] += cost["used"]
        if rec["status"] == "verified":
            report.update({"outcome": "verified", "verified": True,
                           "value": rec["value"],
                           "value_type": rec["value_type"],
                           "effect_proposal": _copy(effect) if effect else None})
            break
    report["cost"]["attempts_used"] += spent
    if not report["verified"]:
        report["outcome"] = _outcome_from(
            report["attempts"], False,
            default=checkpoint["outcome"] if checkpoint["outcome"] !=
            "verified" else "exhausted")
    # "rechecked" means a checker actually ran on this resume, not merely
    # that resume finished.
    report["rechecked"] = spent > 0
    return {"ok": True, "reasons": [], "restart": None, "report": report}