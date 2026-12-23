"""The two answers a handler can give about an entry.

A handler is a small function ``post(entry, user)`` that turns ONE waiting entry
into the ERP's own record, under the ERP's own rules.  It answers:

    Posted(ref)     "done - it is now ERP record <ref>"      e.g. Posted("PP-000123")
    Rejected(note)  "the ERP's rules refuse it, because ..." (plain words, shown on the device)

Anything else (a crash, the database being busy) is NOT an answer: the entry
simply stays pending and is tried again on the next sync.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Posted:
    ref: str


@dataclass(frozen=True)
class Rejected:
    note: str
