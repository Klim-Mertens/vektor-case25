"""Шесть обязательных сценариев кейса + задание со звёздочкой + полный сезон.

Каждый сценарий — функция, которая собирает свежий контракт, прогоняет поручения
и возвращает (контракт, список шагов). Эти же функции вызывают тесты, демо и ноутбук,
поэтому на защите показываем ровно то, что проверено тестами.

ВСЕ продавцы, фермер и суммы — ТЕСТОВЫЕ (см. data/sellers_test.json).
"""

import json
from datetime import date
from pathlib import Path

from .contract import AdvanceContract
from .params import params_from_dict
from .registry import OkvedMap, SellerRegistry

ROOT = Path(__file__).resolve().parent.parent

# Тестовые продавцы (ИНН с кодом региона 00 — такого региона нет)
SEEDS_A = ("0000000018", "ТЕСТ ООО «Семенной центр»")
AGRO = ("0000000025", "ТЕСТ ООО «Агрохимснаб»")
FUEL = ("0000000032", "ТЕСТ ООО «Нефтеснаб-Агро»")
SEEDS_B = ("0000000040", "ТЕСТ ООО «Семена Юга»")
UNKNOWN = ("0000000057", "ТЕСТ ООО «Ромашка-Трейд»")

OFFICER_1 = "Сотрудник банка №1 (тест)"
OFFICER_2 = "Сотрудник банка №2 (тест)"


def RUB(rubles: int) -> int:
    """Рубли -> копейки. Только целые рубли, чтобы не было соблазна передать float."""
    return rubles * 100


def order(order_id, seller, category, rubles, day):
    return {"order_id": order_id, "seller_inn": seller[0], "seller_name": seller[1],
            "category": category, "amount_kop": RUB(rubles), "date": day}


def make_contract(overrides=None, activate=True):
    """Собрать контракт из файлов config/ и data/. overrides — подмена параметров
    (так тест показывает, что лимиты меняются без правки кода)."""
    okved = OkvedMap.load(ROOT / "data" / "okved_categories.json")
    registry = SellerRegistry.load(ROOT / "data" / "sellers_test.json")
    with open(ROOT / "config" / "advance_params.json", encoding="utf-8") as f:
        raw = json.load(f)
    raw.update(overrides or {})
    params = params_from_dict(raw, okved.categories)
    c = AdvanceContract(params, registry, okved)
    if activate:
        c.activate(date(2027, 3, 1), OFFICER_1)
    return c


# ---------------------------------------------------------------- сценарии
def scenario_1():
    """Оплата семян у продавца из списка в пределах лимита: платёж проходит."""
    c = make_contract()
    return c, [("Семена у проверенного продавца, 450 000 ₽",
                c.pay(order("PP-001", SEEDS_A, "SEEDS", 450_000, "2027-03-05")))]


def scenario_2():
    """Оплата у продавца, которого нет в списке: отказ с причиной."""
    c = make_contract()
    return c, [("Семена у продавца не из реестра, 120 000 ₽",
                c.pay(order("PP-002", UNKNOWN, "SEEDS", 120_000, "2027-03-05")))]


def scenario_3(policy="MANUAL_REVIEW", approve=False):
    """Платёж превышает лимит категории: ручная проверка (или отказ — по параметру)."""
    c = make_contract({"over_category_limit_action": policy})
    steps = [("Топливо 600 000 ₽ (лимит категории 30% = 900 000 ₽)",
              c.pay(order("PP-010", FUEL, "FUEL", 600_000, "2027-03-10"))),
             ("Ещё топливо 400 000 ₽: итого 1 000 000 ₽ > 900 000 ₽",
              c.pay(order("PP-011", FUEL, "FUEL", 400_000, "2027-03-20")))]
    if policy == "MANUAL_REVIEW":
        comment = ("подтверждена сезонная потребность" if approve
                   else "лимит превышен без обоснования")
        steps.append((f"Решение сотрудника: {'одобрить' if approve else 'отклонить'}",
                      c.review("PP-011", OFFICER_1, approve, comment, date(2027, 3, 21))))
    return c, steps


def scenario_4():
    """Срок аванса истёк: остаток возвращается банку, отчёт сформирован."""
    c = make_contract()
    steps = [("Семена 450 000 ₽", c.pay(order("PP-020", SEEDS_A, "SEEDS", 450_000, "2027-03-05"))),
             ("Удобрения 700 000 ₽", c.pay(order("PP-021", AGRO, "FERTILIZERS", 700_000, "2027-04-02"))),
             ("Топливо 300 000 ₽", c.pay(order("PP-022", FUEL, "FUEL", 300_000, "2027-05-12"))),
             ("Платёж 1 июля, после срока 30 июня",
              c.pay(order("PP-023", FUEL, "FUEL", 100_000, "2027-07-01")))]
    return c, steps


def scenario_5():
    """Продавца исключили после первой оплаты: следующий платёж отклоняется."""
    c = make_contract()
    steps = [("Первая оплата «Семена Юга», 300 000 ₽",
              c.pay(order("PP-030", SEEDS_B, "SEEDS", 300_000, "2027-03-10")))]
    c.exclude_seller(SEEDS_B[0], date(2027, 3, 15),
                     "тестовое основание: в ЕГРЮЛ появилась запись о ликвидации", OFFICER_1)
    steps += [("Вторая оплата тому же продавцу, 200 000 ₽",
               c.pay(order("PP-031", SEEDS_B, "SEEDS", 200_000, "2027-03-20"))),
              ("Попытка обойти: та же оплата задним числом (12 марта)",
               c.pay(order("PP-032", SEEDS_B, "SEEDS", 200_000, "2027-03-12")))]
    return c, steps


def scenario_6():
    """Банк заморозил кошелёк по подозрению в мошенничестве: все операции стоят."""
    c = make_contract()
    steps = [("Удобрения до заморозки, 500 000 ₽",
              c.pay(order("PP-040", AGRO, "FERTILIZERS", 500_000, "2027-03-10")))]
    c.freeze(date(2027, 3, 12), OFFICER_1, "тестовый сигнал антифрода: серия платежей ночью")
    steps += [("Платёж проверенному продавцу во время заморозки",
               c.pay(order("PP-041", SEEDS_A, "SEEDS", 100_000, "2027-03-13"))),
              ("Возврат товара во время заморозки",
               c.refund({"refund_id": "RF-040", "original_order_id": "PP-040",
                         "seller_inn": AGRO[0], "amount_kop": RUB(50_000), "date": "2027-03-13"}))]
    return c, steps


def scenario_star():
    """*: продавец вернул товар — деньги возвращаются в ЦЕЛЕВОЙ кошелёк."""
    c = make_contract()
    steps = [("Удобрения 500 000 ₽", c.pay(order("PP-050", AGRO, "FERTILIZERS", 500_000, "2027-03-10"))),
             ("Возврат части товара, 200 000 ₽",
              c.refund({"refund_id": "RF-050", "original_order_id": "PP-050",
                        "seller_inn": AGRO[0], "amount_kop": RUB(200_000), "date": "2027-03-15"})),
             ("Попытка вернуть больше, чем осталось (400 000 ₽)",
              c.refund({"refund_id": "RF-051", "original_order_id": "PP-050",
                        "seller_inn": AGRO[0], "amount_kop": RUB(400_000), "date": "2027-03-16"})),
             ("«Возврат» от чужого продавца",
              c.refund({"refund_id": "RF-052", "original_order_id": "PP-050",
                        "seller_inn": FUEL[0], "amount_kop": RUB(10_000), "date": "2027-03-16"}))]
    return c, steps


def full_season():
    """Весь сезон одного хозяйства: из него получается пример отчёта для банка."""
    c = make_contract()
    s = []
    s.append(c.pay(order("PP-101", SEEDS_A, "SEEDS", 450_000, "2027-03-05")))
    s.append(c.pay(order("PP-102", UNKNOWN, "SEEDS", 120_000, "2027-03-06")))
    s.append(c.pay(order("PP-103", SEEDS_B, "SEEDS", 300_000, "2027-03-10")))
    c.exclude_seller(SEEDS_B[0], date(2027, 3, 15),
                     "тестовое основание: в ЕГРЮЛ появилась запись о ликвидации", OFFICER_1)
    s.append(c.pay(order("PP-104", SEEDS_B, "SEEDS", 200_000, "2027-03-20")))
    s.append(c.pay(order("PP-105", AGRO, "FERTILIZERS", 650_000, "2027-03-25")))
    s.append(c.pay(order("PP-106", AGRO, "OTHER", 50_000, "2027-03-26")))
    s.append(c.pay(order("PP-107", AGRO, "CPP", 900_000, "2027-04-05")))     # > разового лимита
    s.append(c.pay(order("PP-108", AGRO, "CPP", 380_000, "2027-04-05")))
    s.append(c.refund({"refund_id": "RF-101", "original_order_id": "PP-105",
                       "seller_inn": AGRO[0], "amount_kop": RUB(80_000), "date": "2027-04-10"}))
    s.append(c.pay(order("PP-109", FUEL, "FUEL", 600_000, "2027-04-15")))
    c.freeze(date(2027, 4, 20), OFFICER_1, "тестовый сигнал антифрода: смена устройства фермера")
    s.append(c.pay(order("PP-110", FUEL, "FUEL", 100_000, "2027-04-21")))
    c.unfreeze(date(2027, 4, 22), OFFICER_2, "фермер подтвердил операции в отделении")
    s.append(c.pay(order("PP-111", FUEL, "FUEL", 400_000, "2027-05-10")))   # > 30% -> ручная
    s.append(c.review("PP-111", OFFICER_2, True, "подтверждена сезонная потребность",
                      date(2027, 5, 11)))
    s.append(c.pay(order("PP-112", SEEDS_A, "SEEDS", 80_000, "2027-07-02")))  # после срока
    return c, s


ALL = {
    "1": ("Платёж в пределах лимита проходит", scenario_1),
    "2": ("Продавец не в списке — отказ", scenario_2),
    "3": ("Превышен лимит категории — ручная проверка", scenario_3),
    "4": ("Срок истёк — остаток возвращён, отчёт готов", scenario_4),
    "5": ("Продавца исключили после первого платежа", scenario_5),
    "6": ("Банк заморозил кошелёк", scenario_6),
    "*": ("Возврат товара в целевой кошелёк", scenario_star),
}
