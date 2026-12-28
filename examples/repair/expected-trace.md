# Calculator regression-repair experiment (queue 08, item 3)

**Domain:** button sequences on `apps/calc.bru` (the second example domain;
the flagship reconcile example covers invoice reconciliation).
**Regression** (`regression.json`): injected into the *source string* of the
engine — the canonical file is never modified. `press()` stops replacing a
leading `"0"` with a new digit, so `press(0); press(5)` shows `'05'`.
Arithmetic stays correct because `num()` ignores leading zeros; only the
display regresses (`zero_arithmetic` passes even on the broken engine).
**Agent:** whoever supplies a patch via `propose NAME --patch FILE` (the
bundled `candidates.json` enumerates three; no model is simulated).
**Verdict:** a patch is approved only when it fixes the diagnostic
sequences, preserves every other fixture, AND passes the held-out sequences.
**Acceptance** is a separate decision recorded under `state/accepted/`;
promotion to the canonical engine is out of scope.

## Files

| File | Role |
| --- | --- |
| `driver.py` | diagnose / propose / score / accept / trace commands |
| `regression.json` | the documented find/replace regression |
| `candidates.json` | three candidate patches (one correct, two wrong) |
| `sequences/diagnostic/` | the reported failing sequences (2) |
| `sequences/preservation/` | fixtures a repair must not break (7) |
| `sequences/heldout/` | scored only at review time (3) |
| `state/` | proposals, scores, acceptance decisions (gitignored) |

## The three candidates

1. `restore_zero_check` — restores the original condition. Approved.
2. `numeric_press` — numeric digit append. Fixes diagnostics but breaks
   `floats` (`'30'`) and the held-out `zero_decimal` (`'5'`). Rejected.
3. `backspace_patch` — deletes two characters in `back()`. Does not fix the
   reported failure, breaks the `backspace` fixture, yet passes **all 3
   held-out sequences**: a held-out score alone is not a verdict. Rejected.

## Expected output of `python examples/repair/driver.py trace`

```text
repair trace: calculator regression-repair experiment

regression calc-leading-zero-regression
  press() stops replacing a leading '0' with a new digit, so displays like '05' leak through. Arithmetic stays correct because num() ignores leading zeros; only the display regresses.
diagnostic sequences on the regressed engine:
  diagnostic/leading_zero     FAIL got='05' want='5'
  diagnostic/zero_then_more   FAIL got='050' want='50'
REPORT: failing sequences: leading_zero, zero_then_more

proposal restore_zero_check: Restore the original leading-zero condition in press(). Fixes the reported diagnostics and leaves every other fixture untouched.
  diagnostic/leading_zero     PASS got='5' want='5'
  diagnostic/zero_then_more   PASS got='50' want='50'
proposal recorded: examples\repair\state\propose-restore_zero_check.json
diagnostics: 2/2

scoring restore_zero_check against diagnostic + preservation + held-out:
  diagnostic/leading_zero     PASS got='5' want='5'
  diagnostic/zero_then_more   PASS got='50' want='50'
  preservation/addition         PASS got='15' want='15'
  preservation/backspace        PASS got='5' want='5'
  preservation/divzero          PASS got='Error: line 152: division by zero' want=*'Error'*
  preservation/floats           PASS got='3' want='3'
  preservation/guard            PASS got='0' want='0'
  preservation/memory           PASS got='42' want='42'
  preservation/negate_percent   PASS got='0.5' want='0.5'
  heldout/zero_arithmetic  PASS got='10' want='10'
  heldout/zero_back_digits PASS got='3' want='3'
  heldout/zero_decimal     PASS got='0.5' want='0.5'
VERDICT: restore_zero_check: APPROVED (fixes diagnostics 2/2, preserves fixtures 7/7, held-out 3/3)

proposal numeric_press: Rewrite digit append numerically as str(num(display) * 10 + num(d)). Fixes the leading-zero diagnostics but discards float tails ('0.' loses its fraction) so the floats fixture regresses to '30'.
  diagnostic/leading_zero     PASS got='5' want='5'
  diagnostic/zero_then_more   PASS got='50' want='50'
proposal recorded: examples\repair\state\propose-numeric_press.json
diagnostics: 2/2

scoring numeric_press against diagnostic + preservation + held-out:
  diagnostic/leading_zero     PASS got='5' want='5'
  diagnostic/zero_then_more   PASS got='50' want='50'
  preservation/addition         PASS got='15' want='15'
  preservation/backspace        PASS got='5' want='5'
  preservation/divzero          PASS got='Error: line 152: division by zero' want=*'Error'*
  preservation/floats           FAIL got='30' want='3'
  preservation/guard            PASS got='0' want='0'
  preservation/memory           PASS got='42' want='42'
  preservation/negate_percent   PASS got='0.5' want='0.5'
  heldout/zero_arithmetic  PASS got='10' want='10'
  heldout/zero_back_digits PASS got='3' want='3'
  heldout/zero_decimal     FAIL got='5' want='0.5'
VERDICT: numeric_press: REJECTED (fixes diagnostics 2/2, preserves fixtures 6/7, held-out 2/3)

proposal backspace_patch: Change the back() loop bound from len(display) - 1 to len(display) - 2 so backspace deletes two characters. This does not fix the reported leading-zero failure, breaks the backspace preservation fixture, yet passes every held-out sequence - proof that a held-out score alone is not a verdict.
  diagnostic/leading_zero     FAIL got='05' want='5'
  diagnostic/zero_then_more   FAIL got='050' want='50'
proposal recorded: examples\repair\state\propose-backspace_patch.json
diagnostics: 0/2

scoring backspace_patch against diagnostic + preservation + held-out:
  diagnostic/leading_zero     FAIL got='05' want='5'
  diagnostic/zero_then_more   FAIL got='050' want='50'
  preservation/addition         PASS got='15' want='15'
  preservation/backspace        FAIL got='0' want='5'
  preservation/divzero          PASS got='Error: line 152: division by zero' want=*'Error'*
  preservation/floats           PASS got='3' want='3'
  preservation/guard            PASS got='0' want='0'
  preservation/memory           PASS got='42' want='42'
  preservation/negate_percent   PASS got='0.5' want='0.5'
  heldout/zero_arithmetic  PASS got='10' want='10'
  heldout/zero_back_digits PASS got='3' want='3'
  heldout/zero_decimal     PASS got='0.5' want='0.5'
VERDICT: backspace_patch: REJECTED (fixes diagnostics 0/2, preserves fixtures 6/7, held-out 3/3)

accept restore_zero_check: verdict snapshot APPROVED recorded with the decision
note: apps/calc.bru unchanged; acceptance lives in state/accepted/

summary: restore_zero_check is the only approved candidate; backspace_patch passes all held-out sequences yet is rejected
```