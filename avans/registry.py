"""Реестр проверенных продавцов и справочник «категория расходов -> коды ОКВЭД 2».

Реестр ведёт банк: продавец попадает туда после проверки по ЕГРЮЛ (egrul.nalog.ru)
и может быть исключён (например, ликвидация или подозрение в обналичивании).
"""

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

from .inn import is_valid_inn


def okved_matches(seller_code: str, allowed_code: str) -> bool:
    """Код продавца входит в разрешённую группировку?

    '46.71.2' входит в '46.71', но '46.710' — НЕ входит в '46.71'
    (сравниваем по частям через точку, а не простым startswith).
    """
    s, a = seller_code.split("."), allowed_code.split(".")
    return s[:len(a)] == a


class OkvedMap:
    """Категории расходов и разрешённые для них коды ОКВЭД 2."""

    def __init__(self, data: dict):
        self.source = data.get("source", "")
        self.categories = {c["code"]: c for c in data["categories"]}

    @classmethod
    def load(cls, path):
        with open(Path(path), encoding="utf-8") as f:
            return cls(json.load(f))

    def name(self, category: str) -> str:
        return self.categories[category]["name"]

    def seller_fits(self, seller_okved, category: str) -> Optional[str]:
        """Вернёт подходящий код ОКВЭД продавца или None."""
        for code in seller_okved:
            for allowed in self.categories[category]["okved"]:
                if okved_matches(code, allowed["code"]):
                    return code
        return None


@dataclass
class Seller:
    inn: str
    name: str
    okved: list
    verified_on: date
    source: str
    is_test: bool
    excluded_on: Optional[date] = None
    exclusion_reason: str = ""
    history: list = field(default_factory=list)


class SellerRegistry:
    def __init__(self):
        self._sellers = {}

    @classmethod
    def load(cls, path):
        with open(Path(path), encoding="utf-8") as f:
            data = json.load(f)
        reg = cls()
        for s in data["sellers"]:
            reg.add(s["inn"], s["name"], s["okved"], date.fromisoformat(s["verified_on"]),
                    s["source"], s.get("is_test", False))
        return reg

    def add(self, inn, name, okved, verified_on, source, is_test=False):
        if not is_valid_inn(inn):
            raise ValueError(f"ИНН {inn!r} не проходит контрольную сумму")
        self._sellers[inn] = Seller(inn, name, list(okved), verified_on, source, is_test)

    def exclude(self, inn: str, on_date: date, reason: str, officer: str):
        """Исключить продавца. Запись не удаляется, чтобы отчёт помнил историю."""
        s = self._sellers[inn]
        s.excluded_on, s.exclusion_reason = on_date, reason
        s.history.append((on_date.isoformat(), "EXCLUDED", reason, officer))

    def get(self, inn: str) -> Optional[Seller]:
        return self._sellers.get(inn)

    def all(self):
        return list(self._sellers.values())
