# Comparing verified answers

When several answers satisfy the same check, does trying another strategy
improve the answer enough to justify another trial? Run
`PYTHONPATH=. python3 examples/compare.py` from the repository root.

Both candidates make six units of change using denominations 1, 3 and 4.
The first uses three coins and costs seven interpreter units. The second
uses two coins and costs ten units. A host that prefers fewer coins can
rank answers by negative coin count. The cheaper execution loses.

## Host contract

Pass keyword arguments to `bruh.experiments.run_experiment`. The manifest
stays at version 1. Only the host chooses the mode and supplies callbacks.

| Mode | Stopping rule | Selection |
| --- | --- | --- |
| `first_verified` (default) | First pass or existing limit | First pass, unchanged report |
| `evaluate_all` | All candidates or limit | None, inspect `attempts` |
| `best_verified` | All candidates or limit | Highest finite score among verified, scored answers after all trials |

The comparison modes require an empty registry because an arbitrary Python
capability may have external effects. Each trial still gets a fresh interpreter,
a copied fixture, captured output, a separate audit snapshot, and only modules
supplied by the host. Use deterministic, side-effect-free host callbacks.
These run in process, outside the interpreter budget. The
[trust model](../trust-model.md) still applies.

* The checker receives copies of the original fixture and result. It must
  return a Boolean in comparison modes. A checker error stops the experiment.
* Only `best_verified` accepts and requires `scorer(fixture, value)`. It
  receives separate copies after verification. Return a Python int or finite
  float. Missing values, Booleans, other types and non-finite values produce
  `invalid_score`. Exceptions produce `scorer_failed`. Inspect `score_error`
  on each attempt. Such results keep their verdict and cannot win.
  Ties favor lower priority numbers, then earlier declarations.
* `max_budget` applies per trial. A budget stop counts as a blocked attempt.
  Remaining trials can run. `complete` means every candidate was attempted,
  including blocked ones. A pause via `stop_after` yields `paused` while
  allowance remains. A binding manifest attempt limit yields `exhausted`.
  Neither partial outcome selects a candidate or proposes an effect.
* With no passes, existing rejection and blocking rules apply. With passes,
  collection returns `evaluated`. Ranking returns `unranked` if no score is
  usable. Only selection sets top-level `verified` and `value`. Check
  `selected` for the candidate name. A selection only compares available
  evidence. Review failures and exclusions before approving any proposal.
  The runner never commits an effect or grants approval.

## Handoff

Default checkpoints remain schema 1. Comparisons use schema 2 so older
readers reject them. Retain the latest checkpoint revision in trusted host
storage separately from the exported JSON. Computing the expected revision
from incoming data would trust edits to scores, permissions and allowance.

```python
from bruh.checkpoints import make_checkpoint, resume_experiment, revision
from examples.compare import SOURCE, MANIFEST, experiment, valid, fewer_coins

options = dict(mode="best_verified", scorer=fewer_coins)
partial = experiment(stop_after=1, **options)
cp = make_checkpoint("change", SOURCE, 6, MANIFEST, partial)
saved = revision(cp)  # save at export, before handing off cp
result = resume_experiment(cp, SOURCE, 6, valid, expected_revision=saved, **options)
assert result["ok"] and result["report"]["selected"] == "equal pair"
```

Supply the same mode, callbacks, modules and unit budget. Increment
`policy_version` for changes to scoring, modules or permissions and
`checker_version` for checker changes. Resume screens inputs again and
checks previous verdicts and scores before spending remaining attempts.
A selected candidate from the checkpoint also runs again under the current
checker and scorer. This costs execution units and appears in
`verification` without consuming a new strategy attempt. Completed
comparisons without selection require human review.

## Small benchmark

CPython 3.10.12 on Linux x86-64, upstream `128ad72` and this change.
Each cell in the samples column measures 1,000 calls in milliseconds,
including inspection and trial setup. Printing and checkpointing are excluded.

| Runner | Samples | Median µs/call |
| --- | --- | ---: |
| Upstream | 318.9, 306.2, 301.9, 298.2, 298.3, 298.7, 298.7 | 298.7 |
| Default | 305.6, 295.7, 294.8, 298.1, 296.7, 296.1, 297.7 | 296.7 |
| Collect | 496.2, 479.8, 478.6, 480.0, 479.0, 479.8, 473.9 | 479.8 |
| Rank | 504.2, 490.5, 487.1, 486.1, 485.4, 486.1, 486.9 | 486.9 |

The default difference falls within run-to-run variation. Collecting and
ranking cost about 61% and 63% more than upstream on this tiny fixture.
Both run a second interpreter. Keep early stopping when any pass suffices.

Reproduce from the checkout on a POSIX host, using the same example for
both versions. The temporary directory holds the upstream package.

```sh
base=$(mktemp -d)
git archive 128ad72 bruh | tar -x -C "$base"
root=$PWD
(
  cd "$base" && mkdir bench && cd bench
  for package in "$base" "$root"; do
    PYTHONPATH="$package:$root/examples" python3 -m timeit -v -r 7 -n 1000 \
      -s 'from compare import experiment' 'experiment()'
  done
)
PYTHONPATH=.:examples python3 -m timeit -v -r 7 -n 1000 \
  -s 'from compare import experiment' 'experiment(mode="evaluate_all")'
PYTHONPATH=.:examples python3 -m timeit -v -r 7 -n 1000 \
  -s 'from compare import experiment, fewer_coins' \
  'experiment(mode="best_verified", scorer=fewer_coins)'
```
