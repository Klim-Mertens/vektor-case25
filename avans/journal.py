"""Журнал решений: каждая операция -> какое правило сработало и чем закончилось.

Журнал только дописывается (append-only). Каждая запись хранит хеш предыдущей,
как звенья цепи: если кто-то тихо поправит старую запись, verify() это заметит.
Это не блокчейн, а простой и проверяемый приём защиты от подделки журнала.
"""

import hashlib
import json

GENESIS = "0" * 64


class Journal:
    def __init__(self):
        self._entries = []

    def write(self, **fields) -> dict:
        prev = self._entries[-1]["hash"] if self._entries else GENESIS
        entry = {"seq": len(self._entries) + 1, **fields, "prev_hash": prev}
        entry["hash"] = self._hash(entry)
        self._entries.append(entry)
        return entry

    @staticmethod
    def _hash(entry: dict) -> str:
        body = {k: v for k, v in entry.items() if k != "hash"}
        raw = json.dumps(body, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def verify(self) -> bool:
        prev = GENESIS
        for e in self._entries:
            if e["prev_hash"] != prev or self._hash(e) != e["hash"]:
                return False
            prev = e["hash"]
        return True

    @property
    def entries(self):
        # Отдаём копии: снаружи нельзя «подправить» журнал через ссылку
        return [dict(e) for e in self._entries]

    @property
    def last_hash(self) -> str:
        return self._entries[-1]["hash"] if self._entries else GENESIS
