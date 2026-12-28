# Bruh trust model

*How bruh constrains authority when the author of a program cannot be
trusted. Drafted after the flagship reconcile example exposed a real
trust failure; every claim below is checked against the shipped code.*

Design assumption, stated up front:

> Design bruh under the assumption that the author of every program
> could be actively dishonest.

Understandable software is not the same as safe software. A program can
be fully readable and still be malicious, deceptive, or simply wrong.
Legibility answers "what does this do?"; the trust model answers "what
may this do, who says so, and who proves it?"

## 1. The finding that started this document

The first version of `examples/reconcile/driver.py` printed a
counterexample explanation as a fixed string: *"two rows with id A and
expects 2000."* That was true for the shipped fixture — until the same
driver was pointed at different data. With rows `X=450, Y=200, X=450`
(a duplicate id `X`, governing total 650), the driver still explained the
failure as *A / 2000*.

The calculation worked. The explanation was false.

This matters more than it sounds: a false explanation is a program
asserting facts its data does not support. It is deception even when the
author meant well, because nothing forced the prose to come from the
evidence. The fix is in the shipped driver: `explain_first_attempt`
derives duplicate ids, amounts and the governing total from the actual
fixture and report, and the expected trace now says so. If an explanation
can be stale, an explanation is a finding, not a detail.

The general rule this document grows out of: **never let a claim
automatically become a verified fact — including claims a program makes
about itself.**

## 2. What kinds of statements can an agent program make?

Every statement a program produces deserves a trust classification. The
table below names the classes bruh uses today, plus two proposed
mechanisms. **The `verify()` and `receipt()` rows are proposals only;
they are not runnable syntax and must not be advertised as such.**

| Mechanism | Trust class | Status |
| --- | --- | --- |
| `intent "..."` declaration | Claimed | shipped — a stated purpose, never evidence of behavior |
| `goal "..."` declaration | Declared | shipped — names a unit of work, not its correctness |
| `describe()` | Observed metadata | shipped — live snapshot of interpreter state |
| `inspect_source()` / `inspect` | Static analysis | shipped — source-only inventory, runs nothing |
| capability registry gate | Authorized | shipped — the host decides; the program asks |
| `audit()` | Recorded | shipped — the in-process log is the subject's own; the monitor mirrors every event into a tamper-evident trail (`bruh/auditlog.py`, see §4 V) |
| `verify()` | Independently checked | **PROPOSED** — not runnable; would let the host, not the agent, recheck results |
| `receipt()` | Confirmed | **PROPOSED** — not runnable; would tie success to host-owned durable evidence (`bruh.store.ReceiptStore` is the closest shipped analogue, and it is a host API, not language syntax) |

The discipline: a claim should never automatically become a verified
fact. Classification decides what a statement may be used for. A
`declared` goal is not a `verified` result; a `recorded` audit entry is
not an `authorized` permission; a program's own `intent` never constrains
its behavior.

## 3. Reference-monitor architecture

The structural answer is the classic one from security science: a
[reference monitor](https://csrc.nist.gov/glossary/term/reference_monitor)
(NIST glossary) — an always-invoked, tamper-proof mediation point sitting
between subjects and every object they touch.

~~~
        human / host user
              │  owns policies, budgets, checkers, stores
   ┌──────────▼──────────┐
   │   trusted host       │   ← reference monitor: capabilities,
   │  (Python, stdlib)    │     budgets, screening, checkpoints,
   └──────────┬──────────┘     receipts, verification
              │  mediates every effect
   ┌──────────▼──────────┐
   │  untrusted agent     │   ← bruh program: may be wrong,
   │  program (.bru)      │     deceptive or hostile
   └─────────────────────┘
~~~

The bruh program is the *subject*: everything it says about itself is a
claim. The host is the *monitor*: it owns the capability registry, the
input screening (`input_validator`, `conflict_check`), the attempt budget
(governed by the manifest, never by the program), the checkpoint
validation, the checker, and the receipt store. Effects cross the
boundary only through the monitor, and the monitor never trusts the
subject's account of what happened.

This matches the direction of current AI-security guidance: OWASP
[excessive agency](https://genai.owasp.org/llmrisk/llm062025-excessive-agency/)
warns against granting models authority they have not earned, and
OWASP's [logging guidance](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html)
insists the log be tamper-evident and originate outside the component
being logged.

## 4. Seven principles

1. **Zero implicit trust.** No component is trusted because it is
   nearby, familiar, or "from the same team" — including code written by
   another AI. Every import, candidate function and module source is
   untrusted until the host's checks say otherwise.
2. **Intent is a claim.** An `intent` declaration states purpose, not
   behavior. Discrepancies between declared intent and observed actions
   are visible artifacts (audit vs. inspection), never silently forgiven.
3. **Permissions are externally owned.** A program can request a
   capability; only the host grants it. The proposed (non-runnable) shape
   makes this explicit:

   ~~~bruh
   # PROPOSED — not runnable syntax
   policy InvoiceProcessor {
       allow read "invoices"
       allow write "verified_totals"
       deny network
       deny subprocess
       deny external_memory
       limit writes 1
       limit execution 5000
   }
   ~~~

   What ships today: the capability registry
   (`bruh/capabilities.py`), the host-owned experiment budget
   (`bruh/runner.py`, manifest-governed), and the trial profile that
   denies `remember`/clock during candidate evaluation.
4. **Verification is independent of the agent.** The checker is supplied
   by the host and always sees the original input. A candidate is never
   its own judge; a failing checker is an error, never a pass; and a
   nonempty checker result with a negative verdict must never count as
   success through truthiness (now enforced: `_checker_verdict`
   honors an explicit `{"verdict": False}` as a rejection,
   regression-pinned).
5. **The audit originates outside the program.** The in-process
   `audit()` is a useful record, but by itself it is a claim by the
   logged subject. Durable evidence must be written by the monitor —
   today that is the checkpoint (host-written JSON, revisions as
   sha256 hashes), the receipt store (host-owned sqlite3, write and
   receipt in one transaction), and the hash-chained audit trail
   (`bruh/auditlog.py`): the monitor mirrors every event to a JSONL
   trail whose records carry `prev_hash` and a sha256 of their
   contents, so `verify_trail` reports any edit, deletion or forged
   append. A chain cannot stop an attacker who recomputes every
   downstream hash, so it pairs with the commitments above.
6. **Verification is specific.** A verdict must state what was checked
   and what remains unknown — not a bare boolean. This is the lesson of
   the §1 finding: "expected 2000" is only meaningful alongside "two
   rows with id A, amounts 1200/1200, candidate reported 3200."
7. **Uncertainty is legitimate.** An honest result may be unresolved.
   A conflicting fixture yields a focused question and zero writes; a
   spent attempt budget ends in `ask_human`, not in a silent retry. A
   legitimate uncertain report looks like:

   ~~~json
   {"calculation": "verified", "authorization": "denied",
    "privacy": "unverified", "intent_alignment": "unknown",
    "commit": "blocked"}
   ~~~

## 5. Current state of protections (honest table)

Where bruh actually stands against a hostile author, checked against the
code as of this document:

| Protection | Status | Evidence / gap |
| --- | --- | --- |
| Capability registry (host decides) | ✅ | `bruh/capabilities.py` two-sided gate; shipped |
| Host-supplied checker on original input | ✅ | `bruh/experiments.py`; failing checker is never a pass — including a structured `{"verdict": False}`, honored rather than lost to truthiness (regression-pinned) |
| Isolated execution environment | 🟡 | Fresh interpreter per candidate, `use` disabled, print captured; `bruh/sandbox.py` additionally offers a fresh OS process per run with a wall-clock kill, fresh memory and no capability smuggling (5 regression tests) — but the process still runs as the same user, so no OS-level isolation |
| Source inspection before execution | 🟡 | `bruh/analysis.py` is sound on the tuple AST, but static analysis of a Turing-complete language cannot bound runtime behavior |
| Budgets and attempt limits | 🟡 | Manifest governs; budget/manifest contradictions rejected; but statement-counting cannot interrupt a blocking host callback |
| Protected audit trail | ✅ | `audit()` hands out deep copies; the monitor mirrors events to `bruh/auditlog.py`, a hash-chained trail `verify_trail` re-checks end to end (regression-tested; pairs with the receipt store as external commitment) |
| Information-flow control | 🟡 | The trial profile denies persistent-memory capabilities by default and `default_registry` accepts an opt-in `flow_policy` the host checks on every `remember` write (regression-tested); a plain interpreter without a policy still shares one memory until language-level taint tracking ships |
| Intent verification | 🟡 | The runner now builds a host-side intent report from the audit log only — declared intents, agents and grants beside observed goals and capability calls — and an opt-in `intent_policy` whose rejection fails the run visibly (7 regression tests); intents remain free text, so matching a claim to behavior still needs host-supplied rules |
| Process/memory isolation | 🟡 | `run_isolated` gives each run its own OS process: memory cannot leak between runs and a hung run is killed against a wall clock (regression-tested). The in-process runner still shares the host's address space, and a process boundary is not a sandbox — real OS isolation (separate user, container) stays open |
| Malicious-author protection | 🟡 | Screening, validation of checkpoints-as-claims and manifest-governed limits are all host-side; hostile-input hardening is now regression-pinned end-to-end (deep nesting, garbage bytes, floods, lying output — 7 `TestHostileInputs` tests) — but the surface is not proven at scale, so this stays yellow |

> **The current interpreter should not yet be considered a security
> sandbox for hostile programs.**

That sentence is a roadmap input, not an apology. The queue item for
security hardening (see `docs/agent-roadmap.md`) exists because the gap
between the ✅ rows and the ❌ rows is the work.

## 6. Investigating beliefs: the fifth principle as a runtime concept

Bashar's fifth step — *constantly investigating your beliefs* — maps
onto a discipline the runtime can enforce: every fact in a bruh report
carries an epistemic status. The system distinguishes:

| Status | Meaning | Shipped example |
| --- | --- | --- |
| **told** | the program claims it | `intent`, candidate `assumption` fields |
| **observed** | the host measured it | audit events, `describe()`, captured output |
| **established** | the host independently verified it | checker verdict on original input, replay comparison |
| **authorized** | the monitor granted it | capability grants, manifest allowance, receipt |
| **cannot-know** | no evidence exists either way | unresolved conflict → `ask_human`; honest `unknown` fields |

A design that keeps these five statuses apart cannot quietly promote a
`told` fact into an `established` one — which is exactly the failure the
§1 finding committed.

The separation is now a runtime concept, not just a reading discipline
(queue 10): `bruh/beliefs.py` names the five statuses, and
`FACT_STATUS_MAP` says which shipped intent-report field carries which
one — declarations stay **told**, audit-derived fields stay
**observed**, grants are **authorized**, and `established` is
deliberately absent because no shipped report field is host-verified
by itself. `establish()` is the only promotion path and requires
non-empty host-measured evidence (a checker verdict on original input,
a replay comparison), so program output, `audit()` entries and
declarations can never become **established**. The intent report now
carries a `fact_statuses` field so consumers read statuses, not raw
fields; 7 `TestBeliefs` regressions pin the separation. Honest
boundary: the guard stops a *program* from self-promoting; a host that
calls `establish()` without real verification would be lying on the
host's side of the line, which no module can detect.

## 7. The defining principle

> Every declaration is a claim. Every permission is externally granted.
> Every consequential action is independently observed. Every assertion
> of success requires evidence.

And the goal this points toward:

> Bruh should be designed so that an agent does not need to be
> trustworthy for its authority to remain constrained.

Trust, in the end, is what you do not need when the monitor is right.