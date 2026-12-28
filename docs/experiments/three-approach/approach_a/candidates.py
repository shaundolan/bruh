"""Approach A candidate strategies (task source, Python stdlib only).

Same two candidates, same declared assumptions and same priorities as
the manifest used by approach B (examples/reconcile) and approach C
(approach_c/candidates.bru). The revision hash of THIS file is the
program revision recorded in the checkpoint, exactly as approach B
hashes reconcile.bru.
"""


def sum_rows(rows):
    """Assumption: invoice ids are unique, so every row is one invoice."""
    total = 0
    for row in rows:
        total = total + row["cents"]
    return total


def total_by_id(rows):
    """Assumption: rows sharing an id carry the same amount, so the
    first occurrence governs."""
    total = 0
    seen = {}
    for row in rows:
        if row["id"] not in seen:
            seen[row["id"]] = True
            total = total + row["cents"]
    return total