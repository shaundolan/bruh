"""Host-owned receipt store for experiment commits (queue item 06).

The flagship demonstration commits exactly one effect: a host-owned test
store keyed by (run_id, effect_id). The write and its receipt are saved
together in one transaction (standard-library sqlite3):

  * an identical repeated commit returns the original receipt;
  * the same effect ID with different content fails with EffectConflict and
    writes nothing;
  * a process restart against the same file sees the same receipts.

External integrations are deliberately left out until their retry
guarantees are defined. This is a host API (``from bruh.store import
ReceiptStore``), not part of the CLI or the agent protocol. Zero third-party
dependencies: stdlib sqlite3 only.
"""

import json
import sqlite3

__all__ = ["EffectConflict", "ReceiptStore"]


class EffectConflict(Exception):
    """The same (run_id, effect_id) was already committed with different
    content. The original effect and receipt stay untouched."""


def _canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


class ReceiptStore:
    """Append-only (run_id, effect_id) -> (payload, receipt) store.

    ``path`` is a sqlite file or ':memory:' (default). Keys are compared on
    the canonical JSON form of the payload, so a repeat request that only
    differs in key order is still recognised as the identical request.
    """

    def __init__(self, path=":memory:"):
        self._conn = sqlite3.connect(path)
        with self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS effects ("
                " run_id TEXT NOT NULL,"
                " effect_id TEXT NOT NULL,"
                " payload TEXT NOT NULL,"
                " PRIMARY KEY (run_id, effect_id))")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS receipts ("
                " run_id TEXT NOT NULL,"
                " effect_id TEXT NOT NULL,"
                " receipt TEXT NOT NULL,"
                " PRIMARY KEY (run_id, effect_id))")

    def commit(self, run_id, effect_id, payload):
        """Write the effect and its receipt in one transaction.

        Returns the receipt dict. Repeating the commit with identical
        content returns the original receipt; the same ID with different
        content raises EffectConflict without writing anything.
        """
        for label, value in (("run_id", run_id), ("effect_id", effect_id)):
            if not isinstance(value, str) or not value:
                raise ValueError(f"{label} must be a non-empty string")
        canonical = _canonical(payload)
        # One transaction: both inserts land or neither does. An
        # EffectConflict raised inside rolls the transaction back, so the
        # original effect and receipt stay untouched.
        with self._conn:
            existing = self._conn.execute(
                "SELECT payload FROM effects "
                "WHERE run_id = ? AND effect_id = ?",
                (run_id, effect_id)).fetchone()
            if existing is not None:
                if existing[0] != canonical:
                    raise EffectConflict(
                        f"effect {effect_id!r} in run {run_id!r} was already "
                        "committed with different content")
                receipt = self._conn.execute(
                    "SELECT receipt FROM receipts "
                    "WHERE run_id = ? AND effect_id = ?",
                    (run_id, effect_id)).fetchone()
                return json.loads(receipt[0])
            receipt = {"run_id": run_id, "effect_id": effect_id,
                       "payload": payload, "status": "committed"}
            receipt_json = _canonical(receipt)
            self._conn.execute(
                "INSERT INTO effects (run_id, effect_id, payload) "
                "VALUES (?, ?, ?)", (run_id, effect_id, canonical))
            self._conn.execute(
                "INSERT INTO receipts (run_id, effect_id, receipt) "
                "VALUES (?, ?, ?)", (run_id, effect_id, receipt_json))
            return receipt

    def get_receipt(self, run_id, effect_id):
        """The stored receipt, or None when this effect was never committed."""
        row = self._conn.execute(
            "SELECT receipt FROM receipts "
            "WHERE run_id = ? AND effect_id = ?",
            (run_id, effect_id)).fetchone()
        return json.loads(row[0]) if row is not None else None

    def close(self):
        self._conn.close()