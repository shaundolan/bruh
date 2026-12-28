"""Compare two ways to make six units of change. Run with PYTHONPATH=."""
from bruh.experiments import run_experiment

SOURCE = """
fn greedy(total) { return [4, 1, 1] }
fn pairs(total) {
  let half = total / 2
  return [half, half]
}
"""
MANIFEST = {
    "version": 1,
    "candidates": [
        {"name": "largest first", "fn": "greedy", "assumption": "four fits"},
        {"name": "equal pair", "fn": "pairs", "assumption": "half is a coin"},
    ],
}


def valid(total, coins):
    return (isinstance(coins, list)
            and all(type(c) in (int, float) and c in (1, 3, 4) for c in coins)
            and sum(coins) == total)


def fewer_coins(total, coins):
    return -len(coins)


def experiment(**options):
    return run_experiment(SOURCE, MANIFEST, 6, valid, **options)


if __name__ == "__main__":
    for mode in ("first_verified", "evaluate_all", "best_verified"):
        report = experiment(mode=mode, scorer=fewer_coins if mode == "best_verified" else None)
        print(mode, report["outcome"], "selection", report["value"])
        for row in report["attempts"]:
            print(" ", row["candidate"], row["value"], row["status"],
                  "units", row["evidence"]["cost"]["used"], "score", row.get("score"))
