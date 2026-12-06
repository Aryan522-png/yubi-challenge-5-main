"""Append-only, hash-chained audit trail (each record commits to its predecessor)."""
from __future__ import annotations

import hashlib
import json
from typing import List, Tuple

GENESIS = "0" * 64


def _h(prev: str, body: str) -> str:
    return hashlib.sha256((prev + body).encode()).hexdigest()


class AuditLog:
    def __init__(self) -> None:
        self.records: List[Tuple[str, str]] = []     # (canonical json, hash)
        self.head = GENESIS

    def append(self, **event) -> None:
        body = json.dumps(event, sort_keys=True, separators=(",", ":"), default=str)
        self.head = _h(self.head, body)
        self.records.append((body, self.head))

    @staticmethod
    def verify(records: List[Tuple[str, str]]) -> bool:
        prev = GENESIS
        for body, h in records:
            if _h(prev, body) != h:
                return False
            prev = h
        return True

    def dump(self, path: str) -> None:
        with open(path, "w") as f:
            for body, h in self.records:
                f.write(json.dumps({"hash": h, "event": json.loads(body)}) + "\n")
