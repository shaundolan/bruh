"""Tamper-evident audit trail written by the monitor (queue 09, item 1).

The trust model (§4 principle V) says the audit must originate OUTSIDE the
program: an in-process ``audit_log`` is a record kept by the logged subject
itself. This module ships the durable half of that principle — a hash-chained,
append-only trail that only the host monitor writes.

Design, derived from probes of the shipped interpreter:

  * Every record carries ``prev_hash`` (the sha256 of the previous record)
    and its own ``hash`` over the canonical JSON of everything else, so
    editing, reordering, deleting or forging any record breaks the chain
    and ``verify_trail`` reports exactly where.
  * The trail is a host API (``from bruh.auditlog import AuditTrail``),
    never bruh syntax. The shipped language has no file, network or
    subprocess capability, so a bruh program cannot reach the trail file;
    ``audit()`` hands out deep copies, so a program cannot rewrite the
    in-process log it is shown either.
  * Honesty boundary: a hash chain detects any edit that does not recompute
    every downstream hash. An attacker with write access to the trail file
    AND the algorithm could rewrite a consistent fake chain. That is why
    the trail is meant to be paired with a host-owned commitment outside
    the trail itself (the receipt store or a checkpoint hash), the same
    way the receipt store pairs effect and proof in one transaction.

Zero third-party dependencies: stdlib hashlib and json only.
"""

import hashlib
import json

__all__ = ["AuditTrail", "verify_trail", "GENESIS_HASH"]

GENESIS_HASH = hashlib.sha256(b"").hexdigest()
"""The prev_hash of the first record: sha256 of nothing, derived not chosen."""


def _canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _record_hash(prev_hash, body):
    return hashlib.sha256((prev_hash + _canonical(body)).encode("utf-8")).hexdigest()


class AuditTrail:
    """Append-only, hash-chained event log owned by the host monitor.

    ``path`` is a JSONL file (one canonical JSON record per line). With
    ``path=None`` the trail is memory-only, which is useful for tests and
    for hosts that mirror events into their own durable store.

    Reopening an existing file resumes the chain from its last record, so
    a monitor that restarts mid-run keeps appending verifiably.
    """

    def __init__(self, path=None):
        self.path = path
        self._records = []          # in-memory mirror, kept in order
        self._prev_hash = GENESIS_HASH
        self._seq = 0
        self._fh = None
        if path is not None:
            self._resume()

    # -- monitor side ----------------------------------------------------
    def record(self, event, name="", line=0, **extra):
        """Append one event. Only the host monitor calls this."""
        if not isinstance(event, str) or not event:
            raise ValueError("event must be a non-empty string")
        body = {"seq": self._seq, "event": event, "name": name, "line": line}
        body.update(extra)
        body["prev_hash"] = self._prev_hash
        body["hash"] = _record_hash(self._prev_hash, body)
        self._prev_hash = body["hash"]
        self._seq += 1
        self._records.append(body)
        if self._fh is not None:
            self._fh.write(_canonical(body) + "\n")
            self._fh.flush()
        return body

    def close(self):
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- internals -------------------------------------------------------
    def _resume(self):
        """Open the file for appending, continuing the chain if present."""
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                lines = [ln for ln in fh.read().splitlines() if ln.strip()]
        except FileNotFoundError:
            lines = []
        for ln in lines:
            try:
                body = json.loads(ln)
            except json.JSONDecodeError:
                # A corrupt tail cannot be extended honestly; refuse rather
                # than chain onto garbage. Verification will report it.
                raise ValueError(
                    "trail file contains a non-JSON line; refusing to "
                    "resume the chain on a corrupt tail")
            self._records.append(body)
            self._prev_hash = body.get("hash", "")
            self._seq = int(body.get("seq", -1)) + 1
        self._fh = open(self.path, "a", encoding="utf-8")


def _check_record(body, index):
    """Validate one record's shape and chain link. Returns an error string
    or None when the record is well-formed and correctly linked."""
    if not isinstance(body, dict):
        return f"record {index}: not a JSON object"
    for key in ("seq", "event", "prev_hash", "hash"):
        if key not in body:
            return f"record {index}: missing field {key!r}"
    if body["seq"] != index:
        return f"record {index}: seq is {body['seq']!r}, expected {index}"
    body_without_hash = {k: v for k, v in body.items() if k != "hash"}
    expected = _record_hash(body["prev_hash"], body_without_hash)
    if body["hash"] != expected:
        return f"record {index}: hash does not match its contents"
    return None


def verify_trail(path):
    """Verify a trail file end to end.

    Returns ``(True, record_count)`` when every record is well-formed,
    correctly sequenced and chained. Returns ``(False, reason)`` on the
    first problem: malformed JSON, a missing field, a gap or reorder in
    ``seq``, a broken ``prev_hash`` link, or a hash that does not match
    the record's contents (an edit or a forged append).
    """
    try:
        with open(path, "r", encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return (False, "trail file does not exist")
    prev_hash = GENESIS_HASH
    for index, ln in enumerate(line for line in lines if line.strip()):
        try:
            body = json.loads(ln)
        except json.JSONDecodeError:
            return (False, f"record {index}: not valid JSON")
        problem = _check_record(body, index)
        if problem is not None:
            return (False, problem)
        if body["prev_hash"] != prev_hash:
            return (False,
                    f"record {index}: prev_hash does not link to record "
                    f"{index - 1 if index else 'genesis'}")
        prev_hash = body["hash"]
    return (True, len([ln for ln in lines if ln.strip()]))