"""Параметры аванса: их задаёт банк в JSON-файле, а не программист в коде.

Поменять лимит = поправить config/advance_params.json, программу трогать не нужно.
Все значения строго проверяются при загрузке: «мусор» в конфиге не должен
молча превратиться в лимит 0 или 100 %.
"""

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .inn import is_valid_inn
from .money import is_kopecks

POLICIES = ("REJECT", "MANUAL_REVIEW")  # что делать при превышении доли категории


class ParamsError(ValueError):
    """Ошибка в параметрах аванса."""


@dataclass(frozen=True)  # frozen: после загрузки параметры нельзя случайно поменять
class AdvanceParams:
    advance_id: str
    farmer_name: str
    farmer_inn: str
    amount_kop: int
    start_date: date
    expiry_date: date
    allowed_categories: tuple
    category_limit_pct: dict        # категория -> максимум % от суммы аванса
    max_single_payment_kop: int
    over_category_limit_action: str  # REJECT или MANUAL_REVIEW
    is_test: bool


def _req(d: dict, key: str):
    if key not in d:
        raise ParamsError(f"нет обязательного параметра '{key}'")
    return d[key]


def _parse_date(value, key) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ParamsError(f"'{key}' должен быть датой ГГГГ-ММ-ДД, получено {value!r}")


def params_from_dict(d: dict, known_categories) -> AdvanceParams:
    amount = _req(d, "amount_kop")
    if not is_kopecks(amount) or amount <= 0:
        raise ParamsError("amount_kop должен быть целым числом копеек > 0")

    farmer = _req(d, "farmer")
    if not is_valid_inn(farmer.get("inn")):
        raise ParamsError("ИНН фермера не проходит проверку контрольной суммы")

    start = _parse_date(_req(d, "start_date"), "start_date")
    expiry = _parse_date(_req(d, "expiry_date"), "expiry_date")
    if expiry < start:
        raise ParamsError("срок действия заканчивается раньше, чем начинается")

    cats = tuple(_req(d, "allowed_categories"))
    if not cats:
        raise ParamsError("список разрешённых категорий пуст")
    unknown = [c for c in cats if c not in known_categories]
    if unknown:
        raise ParamsError(f"неизвестные категории: {unknown}")

    limits = dict(_req(d, "category_limit_pct"))
    for c in cats:
        pct = limits.get(c)
        if not is_kopecks(pct) or not 1 <= pct <= 100:  # проценты тоже целые
            raise ParamsError(f"лимит доли для {c} должен быть целым 1..100, получено {pct!r}")
    extra = set(limits) - set(cats)
    if extra:
        raise ParamsError(f"лимиты заданы для неразрешённых категорий: {sorted(extra)}")

    max_single = _req(d, "max_single_payment_kop")
    if not is_kopecks(max_single) or not 0 < max_single <= amount:
        raise ParamsError("max_single_payment_kop должен быть целым, > 0 и не больше суммы аванса")

    action = _req(d, "over_category_limit_action")
    if action not in POLICIES:
        raise ParamsError(f"over_category_limit_action: одно из {POLICIES}")

    return AdvanceParams(
        advance_id=str(_req(d, "advance_id")),
        farmer_name=str(farmer.get("name", "")),
        farmer_inn=farmer["inn"],
        amount_kop=amount,
        start_date=start,
        expiry_date=expiry,
        allowed_categories=cats,
        category_limit_pct={c: limits[c] for c in cats},
        max_single_payment_kop=max_single,
        over_category_limit_action=action,
        is_test=bool(d.get("is_test", False)),
    )


def load_params(path, known_categories) -> AdvanceParams:
    with open(Path(path), encoding="utf-8") as f:
        return params_from_dict(json.load(f), known_categories)
