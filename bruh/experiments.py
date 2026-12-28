"""Manifest-driven experiment runner (queue item 05).

A *manifest* is a versioned JSON-shaped dict that names the input fixture,
the candidate functions, the assumption each candidate rests on, the
independent checker, the deterministic candidate order, an attempt limit
and an optional proposed effect. ``run_experiment`` validates the manifest
and the fixture names/types *before anything runs*, then executes each
candidate in a **fresh interpreter** with a copied input, under a minimal
deterministic capability registry, with ``use`` disabled unless the host
supplies the module, print captured locally, and no remember/clock access
during evaluation (including from nested calls and top-level
initialization).

The checker always sees the **original** input and the candidate's
serialized value. Predicted assumption, observed evidence, candidate
value, check verdict and cost are recorded separately per attempt. A
failing checker is an error (``ExperimentError``), never a pass. Only a
verified result can produce an effect proposal.

Deterministic ordering: explicit ``priority`` ascending first, then
declaration order. By default the search stops at the first verified candidate or
when the attempt limit is reached.

Every attempt record carries its own epistemic status (queue 11): the
candidate's ``assumption`` stays ``told`` (it is a prediction, never
promoted), a blocked candidate records ``cannot-know``, a rejected one
is ``observed`` (the checker measured it and said no), and a verified
one is promoted only through ``beliefs.establish()`` with the checker
verdict on the original input as host evidence.

Outcome codes: ``invalid_input``, ``rejected``, ``blocked``,
``exhausted``, ``verified``. Comparison modes collect all attempts
and optionally rank verified values.
"""

import io
import json
import math
from copy import deepcopy
from contextlib import redirect_stdout

from .analysis import inspect_source
from .beliefs import CANNOT_KNOW, OBSERVED, TOLD, establish, tag
from .interpreter import BruhError
from .parser import ParseError, parse
from .runner import BudgetExhausted, ResultNotSerializable, StructuredRun, _serialize

__all__ = ["ExperimentError", "MANIFEST_VERSION", "candidate_order",
           "run_experiment"]

MANIFEST_VERSION = 1


def candidate_order(candidates):
    """Deterministic order: explicit priority ascending, then declaration
    order. Returns (declaration_index, candidate) pairs. Shared by
    run_experiment and the checkpoint export so 'next eligible' always
    means the same thing the runner would try next."""
    return sorted(enumerate(candidates),
                  key=lambda pair: (pair[1].get("priority", float("inf")),
                                    pair[0]))


class ExperimentError(Exception):
    """Raised for an invalid manifest, an unloadable experiment source,
    a non-serializable fixture or a failing checker. These are host
    setup bugs, never candidate verdicts."""


class _TrialRun(StructuredRun):
    """StructuredRun for the trial profile: ``use`` works only for
    modules whose source the host supplies explicitly."""

    def __init__(self, modules=None, **kwargs):
        self._trial_modules = dict(modules or {})
        super().__init__(**kwargs)

    def exec_use(self, stmt):
        path = stmt[1]
        line = stmt[-1]
        if path not in self._trial_modules:
            self._audit("module_denied", path, line)
            raise BruhError(
                f"module {path!r} is not supplied by the host; imports are "
                "disabled in the trial profile", line)
        program = parse(self._trial_modules[path])
        self._audit("module_loaded", path, line)
        for statement in program[1]:
            self.exec_stmt(statement)


def _validate_manifest(manifest):
    if not isinstance(manifest, dict):
        raise ExperimentError("manifest must be a dict")
    version = manifest.get("version")
    if version != MANIFEST_VERSION or isinstance(version, bool):
        raise ExperimentError(
            f"unsupported manifest version {version!r}; expected {MANIFEST_VERSION}")
    candidates = manifest.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise ExperimentError("manifest 'candidates' must be a non-empty list")
    names = set()
    for index, cand in enumerate(candidates):
        if not isinstance(cand, dict):
            raise ExperimentError(f"candidate {index}: must be a dict")
        for key in ("name", "fn", "assumption"):
            value = cand.get(key)
            if not isinstance(value, str) or not value:
                raise ExperimentError(
                    f"candidate {index}: {key!r} must be a non-empty string")
        if cand["name"] in names:
            raise ExperimentError(f"candidate {index}: duplicate name {cand['name']!r}")
        names.add(cand["name"])
        if "priority" in cand:
            priority = cand["priority"]
            if isinstance(priority, bool) or not isinstance(priority, int):
                raise ExperimentError(
                    f"candidate {index}: 'priority' must be an integer")
    limit = manifest.get("attempt_limit", len(candidates))
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ExperimentError("'attempt_limit' must be an integer >= 1")
    effect = manifest.get("effect")
    if effect is not None:
        if not isinstance(effect, dict) or not isinstance(effect.get("op"), str):
            raise ExperimentError("'effect' must be a dict with a string 'op'")
    goal = manifest.get("goal")
    if goal is not None and not isinstance(goal, str):
        raise ExperimentError("'goal' must be a string")
    return candidates, limit, effect


def _screen_inputs(fixture, input_validator=None, conflict_check=None):
    """Run the host-supplied input contract against the CURRENT fixture.

    Returns ``(problem, kind)``; both are None when the inputs pass. A
    validator problem means outcome ``invalid_input``; a conflict question
    means outcome ``unresolved`` (the validator runs first: invalid input
    short-circuits ambiguity). Shared by ``run_experiment`` and
    ``resume_experiment`` so every path enforces the same contract on the
    same trusted inputs before any candidate runs.
    """
    if input_validator is not None:
        problem = input_validator(fixture)
        if problem:
            return str(problem), "invalid_input"
    if conflict_check is not None:
        question = conflict_check(fixture)
        if question:
            return str(question), "unresolved"
    return None, None


def _checker_verdict(result):
    """Normalize a checker's return value to a boolean verdict.

    A mapping that carries an explicit ``verdict`` key is honored as
    structured: ``{"verdict": False, ...}`` means the checker said no,
    even though a nonempty dict is truthy in Python. Anything else falls
    back to plain truthiness, so bare truthy/falsy checkers behave
    exactly as before.
    """
    if isinstance(result, dict) and "verdict" in result:
        return bool(result["verdict"])
    return bool(result)


def _run_candidate(source, cand, fixture, checker, max_budget, modules, registry,
                   comparison=False):
    """Evaluate one candidate in a fresh interpreter. The checker sees
    the original fixture, never the candidate's copied input."""
    rec = {
        "candidate": cand["name"],
        "fn": cand["fn"],
        "assumption": cand["assumption"],  # predicted, before any evidence
        # Epistemic status (queue 11): the assumption is a prediction and
        # stays told; a blocked attempt has no evidence either way, so the
        # belief starts as an honest cannot-know fact. Only the checker
        # phase below may ever change it.
        "assumption_belief": tag(
            "assumption", cand["assumption"], TOLD,
            "predicted by the candidate author before any evidence"),
        "belief": tag(
            "candidate_value", None, CANNOT_KNOW,
            "candidate blocked before the checker ran; no evidence either way"),
        "status": "blocked",
        "value": None,
        "value_type": None,
        "verdict": None,
        "error": None,
        "error_code": None,
        "evidence": {"output": [], "cost": None},
    }
    stdout_cap = io.StringIO()
    try:
        with redirect_stdout(stdout_cap):
            interp = _TrialRun(
                modules=modules,
                capability_registry=dict(registry or {}),
                budget_units=max_budget)
            if comparison:
                rec["evidence"]["audit"] = interp.audit_log
            try:
                interp.run_source(source)
                fn = interp._lookup_function(cand["fn"], 0)
                if fn is None:
                    raise BruhError(f"no function {cand['fn']!r}", 0)
                if len(fn.params) >= 1:
                    copied = json.loads(json.dumps(fixture))  # copied input
                    value = interp.call_function(fn, [copied], fn.line)
                else:
                    value = interp.call_function(fn, [], fn.line)
            except (BruhError, BudgetExhausted) as exc:
                rec["error"] = str(exc)
                rec["error_code"] = getattr(exc, "code", "goal_error")
                rec["evidence"]["output"] = list(interp.output)
                rec["evidence"]["cost"] = interp.budget_snapshot()
                return rec
            except RecursionError:
                # A runaway recursion in ONE candidate must not abort the
                # whole search; record it as a blocked attempt and move on.
                rec["error"] = "the program recursed beyond the host stack limit"
                rec["error_code"] = "recursion_exhausted"
                rec["evidence"]["output"] = list(interp.output)
                rec["evidence"]["cost"] = interp.budget_snapshot()
                return rec
            try:
                json_value, type_name = _serialize(value)
            except (ResultNotSerializable, RecursionError) as exc:
                if isinstance(exc, RecursionError) and not comparison:
                    raise
                rec["error"] = getattr(exc, "message", "cyclic or deeply nested result")
                rec["error_code"] = "unserializable_result"
                rec["evidence"]["output"] = list(interp.output)
                rec["evidence"]["cost"] = interp.budget_snapshot()
                return rec
    except (BruhError, BudgetExhausted, ResultNotSerializable):
        raise  # unreachable; keeps structure explicit
    # checker phase: original input, candidate value, host-supplied logic
    verdict = _check_value(checker, fixture, json_value, cand["name"], comparison)
    rec["value"] = json_value
    rec["value_type"] = type_name
    rec["verdict"] = verdict
    rec["status"] = "verified" if verdict else "rejected"
    # The checker is the host, and it measured on the original input, so
    # this is the one place a fact may be promoted past observed.
    observed = tag("candidate_value", json_value, OBSERVED,
                   "checker measured the value on the original input")
    if verdict:
        rec["belief"] = establish(
            observed, {"checker": "host verdict on original input"})
    else:
        rec["belief"] = tag(
            "candidate_value", json_value, OBSERVED,
            "checker measured the value on the original input and said no")
    rec["evidence"]["output"] = list(interp.output)
    rec["evidence"]["cost"] = interp.budget_snapshot()
    return rec


def _check_value(checker, fixture, json_value, name, comparison):
    try:
        if comparison:
            verdict = checker(deepcopy(fixture), deepcopy(json_value))
            if isinstance(verdict, dict):
                verdict = verdict.get("verdict")
            if type(verdict) is not bool:
                raise ExperimentError("comparison checker must return a boolean")
        else:
            verdict = _checker_verdict(checker(fixture, json_value))
    except ExperimentError:
        raise
    except Exception as exc:
        raise ExperimentError(
            f"checker failed for candidate {name!r}: {exc}")
    return verdict


def run_experiment(source, manifest, fixture, checker, input_validator=None,
                   conflict_check=None, max_budget=10000, modules=None,
                   registry=None, stop_after=None, *, mode="first_verified",
                   scorer=None):
    """Run the experiment described by ``manifest`` against ``fixture``.

    ``checker(fixture, value)`` is host-supplied and returns a verdict: a
    plain truthy/falsy value works as before, and a mapping with an
    explicit ``verdict`` key is honored as structured, so
    ``{"verdict": False, ...}`` is a rejection rather than an accidental
    pass. A checker that raises is an ExperimentError, never a pass.
    ``input_validator(fixture)`` may return a problem string; a truthy
    problem ends the experiment with outcome ``invalid_input`` and zero
    attempts. ``conflict_check(fixture)`` may return a question string
    when the input itself is ambiguous - a truthy question ends the
    experiment with outcome ``unresolved`` and zero attempts, because no
    authorized strategy may guess. ``modules`` maps ``use`` paths to
    host-supplied module source; anything else is blocked. ``registry`` is
    the deterministic capability allowlist (default: empty, so
    remember/clock are denied).

    Comparison modes require a boolean checker and an empty registry.
    evaluate_all collects evidence only. best_verified maximizes the
    host's scorer(fixture, value) over verified results.
    """
    _check_mode(mode, scorer, registry)
    candidates, limit, effect = _validate_manifest(manifest)
    if not callable(checker):
        raise ExperimentError("checker must be a host callable")
    if input_validator is not None and not callable(input_validator):
        raise ExperimentError("input_validator must be a callable or None")
    if conflict_check is not None and not callable(conflict_check):
        raise ExperimentError("conflict_check must be a callable or None")
    try:
        json.dumps(fixture)
    except (TypeError, ValueError) as exc:
        raise ExperimentError(f"fixture is not JSON-serializable: {exc}")

    # Validate candidate names against the source before anything runs.
    try:
        inventory = inspect_source(source)
    except ParseError as exc:
        raise ExperimentError(f"experiment source failed to parse: {exc}")
    declared = {entry["name"] for entry in inventory["functions"]}
    missing = [cand["fn"] for cand in candidates if cand["fn"] not in declared]
    if missing:
        raise ExperimentError(
            "manifest names functions the source does not declare: "
            + ", ".join(repr(name) for name in missing))

    report = {
        "outcome": "exhausted",
        "verified": False,
        "value": None,
        "value_type": None,
        "problem": None,
        "attempts": [],
        "effect_proposal": None,
        "cost": {"attempts_used": 0, "budget_used_total": 0},
    }

    if mode != "first_verified":
        from .checkpoints import revision
        report.update(mode=mode, selected=None, complete=False,
                      modules_revision=revision(modules or {}))

    # Input contract check (shared with resume): a validator problem is
    # its own outcome, zero attempts; an ambiguity question short-circuits
    # after it. No authorized strategy may guess which record governs.
    problem, kind = _screen_inputs(fixture, input_validator, conflict_check)
    if problem:
        report["outcome"] = kind
        report["problem"] = problem
        return report

    return _evaluate(report, candidates, limit, effect, source, fixture, checker,
                     max_budget, modules, registry, stop_after, mode, scorer)


def _check_mode(mode, scorer, registry):
    if mode not in ("first_verified", "evaluate_all", "best_verified"):
        raise ExperimentError("unknown experiment mode")
    if mode != "first_verified" and registry:
        raise ExperimentError("comparison requires an empty capability registry")
    if mode == "best_verified":
        if not callable(scorer):
            raise ExperimentError("best_verified requires a host scorer")
    elif scorer is not None:
        raise ExperimentError("only best_verified accepts a scorer")


def _score(rec, scorer, fixture):
    rec.update(score=None, score_error=None)
    if rec["status"] != "verified":
        return
    try:
        score = scorer(deepcopy(fixture), deepcopy(rec["value"]))
    except Exception:
        rec["score_error"] = "scorer_failed"
        return
    if type(score) is int or (type(score) is float and math.isfinite(score)):
        rec["score"] = score
    else:
        rec["score_error"] = "invalid_score"


def _evaluate(report, candidates, limit, effect, source, fixture, checker,
              max_budget, modules, registry, stop_after, mode, scorer):
    attempts = report["attempts"]
    comparison = mode != "first_verified"
    ordered = candidate_order(candidates)
    for _, cand in ordered[len(attempts):limit]:
        if stop_after is not None and len(attempts) >= stop_after:
            break
        rec = _run_candidate(source, cand, fixture, checker, max_budget,
                             modules, None if comparison else registry, comparison)
        if scorer is not None:
            _score(rec, scorer, fixture)
        attempts.append(rec)
        report["cost"]["budget_used_total"] += rec["evidence"]["cost"]["used"]
        if not comparison and rec["status"] == "verified":
            break
    report["cost"]["attempts_used"] = len(attempts)

    verified = [rec for rec in attempts if rec["status"] == "verified"]
    if comparison:
        report["complete"] = len(attempts) == len(ordered)
        if not report["complete"]:
            report["outcome"] = "exhausted" if len(attempts) >= limit else "paused"
            return report

    if not verified:
        if any(rec["status"] == "rejected" for rec in attempts):
            report["outcome"] = "rejected"
        elif attempts:
            report["outcome"] = "blocked"
        return report

    if mode == "evaluate_all":
        report["outcome"] = "evaluated"
        return report

    winner = verified[0]
    if mode == "best_verified":
        ranked = [rec for rec in verified if rec["score"] is not None]
        if not ranked:
            report["outcome"] = "unranked"
            return report
        # max keeps the first equal score in deterministic trial order.
        winner = max(ranked, key=lambda rec: rec["score"])
        report["selected"] = winner["candidate"]

    report.update(outcome="verified", verified=True, value=winner["value"],
                  value_type=winner["value_type"], effect_proposal=effect)
    return report