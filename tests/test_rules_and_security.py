"""Проверки «на прочность»: плохие входные данные, запрещённые переходы, подделка журнала."""

from datetime import date

import pytest

from avans import State
from avans.contract import TransitionError
from avans.inn import is_valid_inn
from avans.params import ParamsError
from avans.registry import okved_matches
from avans.scenarios import (AGRO, FUEL, OFFICER_1, OFFICER_2, RUB, SEEDS_A, full_season,
                             make_contract, order)


# ---------- входные данные (V-01)
@pytest.mark.parametrize("field,value", [
    ("amount_kop", 100.5),           # float
    ("amount_kop", "100000"),        # строка
    ("amount_kop", True),            # bool — подкласс int в Python!
    ("amount_kop", -100),
    ("amount_kop", 0),
    ("seller_inn", "0000000019"),    # неверная контрольная цифра
    ("seller_inn", "00000000١8"),    # не-ASCII цифра
    ("date", "05.03.2027"),          # не ISO-формат
    ("order_id", "PP 1; DROP TABLE"),
    ("category", "ALCOHOL"),
])
def test_bad_input_rejected(field, value):
    c = make_contract()
    o = order("PP-900", SEEDS_A, "SEEDS", 1_000, "2027-03-05")
    o[field] = value
    d = c.pay(o)
    assert d.decision == "REJECTED" and d.rule == "V-01"
    assert c.balance_kop == RUB(3_000_000)


def test_missing_fields_rejected():
    c = make_contract()
    d = c.pay({"order_id": "PP-901"})
    assert d.rule == "V-01"


def test_duplicate_order_rejected():
    c = make_contract()
    assert c.pay(order("PP-1", SEEDS_A, "SEEDS", 1_000, "2027-03-05")).ok
    d = c.pay(order("PP-1", SEEDS_A, "SEEDS", 1_000, "2027-03-05"))
    assert d.rule == "U-01"
    assert c.spent_by_cat["SEEDS"] == RUB(1_000)


def test_category_not_allowed():
    c = make_contract()
    d = c.pay(order("PP-2", AGRO, "OTHER", 1_000, "2027-03-05"))
    assert d.rule == "C-01"


def test_seller_okved_must_match_category():
    """Продавец топлива не может «продать семена»."""
    c = make_contract()
    d = c.pay(order("PP-3", FUEL, "SEEDS", 1_000, "2027-03-05"))
    assert d.rule == "P-03"


def test_single_payment_limit():
    c = make_contract()
    d = c.pay(order("PP-4", AGRO, "FERTILIZERS", 800_001, "2027-03-05"))
    assert d.rule == "L-01"
    assert c.pay(order("PP-5", AGRO, "FERTILIZERS", 800_000, "2027-03-05")).ok


def test_limits_come_from_params_not_code():
    c = make_contract({"max_single_payment_kop": RUB(100_000)})
    assert c.pay(order("PP-6", AGRO, "FERTILIZERS", 150_000, "2027-03-05")).rule == "L-01"


def test_payment_before_activation_rejected():
    c = make_contract(activate=False)
    assert c.state == State.ISSUED
    assert c.pay(order("PP-7", SEEDS_A, "SEEDS", 1_000, "2027-03-05")).rule == "S-01"


# ---------- переходы состояний
def test_forbidden_transition_raises_and_is_logged():
    c = make_contract()
    with pytest.raises(TransitionError):
        c.unfreeze(date(2027, 3, 2), OFFICER_2, "нечего размораживать")
    assert c.journal.entries[-1]["decision"] == "REJECTED"
    assert c.state == State.ACTIVE


def test_unfreeze_needs_second_officer():
    c = make_contract()
    c.freeze(date(2027, 3, 2), OFFICER_1, "тест")
    with pytest.raises(PermissionError):
        c.unfreeze(date(2027, 3, 3), OFFICER_1, "сам заморозил — сам разморозил")
    c.unfreeze(date(2027, 3, 3), OFFICER_2, "проверено")
    assert c.state == State.ACTIVE
    assert c.pay(order("PP-8", SEEDS_A, "SEEDS", 1_000, "2027-03-04")).ok


def test_frozen_wallet_at_expiry_returns_money_to_bank():
    c = make_contract()
    c.freeze(date(2027, 6, 1), OFFICER_1, "тест")
    c.expire(date(2027, 7, 1))
    assert c.state == State.CLOSED and c.ledger.balance(c.BANK) == RUB(3_000_000)


def test_cannot_expire_early():
    c = make_contract()
    with pytest.raises(ValueError):
        c.expire(date(2027, 6, 30))


def test_pending_review_cancelled_at_expiry():
    c = make_contract()
    c.pay(order("PP-9", FUEL, "FUEL", 800_000, "2027-03-05"))
    d = c.pay(order("PP-10", FUEL, "FUEL", 200_000, "2027-03-06"))
    assert d.decision == "MANUAL_REVIEW"
    c.expire(date(2027, 7, 1))
    assert not c.pending
    assert any(e["rule"] == "R-02" for e in c.journal.entries)


def test_review_rechecks_seller_exclusion():
    """Сотрудник одобрил, но продавца уже исключили — платёж всё равно не пройдёт."""
    c = make_contract()
    c.pay(order("PP-11", FUEL, "FUEL", 800_000, "2027-03-05"))
    assert c.pay(order("PP-12", FUEL, "FUEL", 200_000, "2027-03-06")).decision == "MANUAL_REVIEW"
    c.exclude_seller(FUEL[0], date(2027, 3, 7), "тест", OFFICER_1)
    d = c.review("PP-12", OFFICER_2, True, "ок", date(2027, 3, 8))
    assert d.rule == "P-02"


# ---------- параметры
@pytest.mark.parametrize("patch", [
    {"amount_kop": 1000.0},
    {"amount_kop": -1},
    {"category_limit_pct": {"SEEDS": 40, "FERTILIZERS": 35, "CPP": 25, "FUEL": 0}},
    {"category_limit_pct": {"SEEDS": 40, "FERTILIZERS": 35, "CPP": 25, "FUEL": 30.5}},
    {"allowed_categories": ["SEEDS", "ALCOHOL"]},
    {"max_single_payment_kop": 10**12},
    {"over_category_limit_action": "IGNORE"},
    {"expiry_date": "2027-02-01"},
    {"farmer": {"name": "x", "inn": "123"}},
])
def test_bad_params_rejected(patch):
    with pytest.raises(ParamsError):
        make_contract(patch)


# ---------- журнал и отчёт
def test_journal_tamper_detected():
    c, _ = full_season()
    assert c.journal.verify()
    c.journal._entries[3]["amount_kop"] += 100   # «подправили» сумму задним числом
    assert not c.journal.verify()


def test_full_season_report_reconciles():
    c, _ = full_season()
    r = c.report
    assert c.state == State.CLOSED
    assert r["reconciliation"]["ok"], r["reconciliation"]
    t = r["totals"]
    assert t["issued_kop"] == t["net_spent_kop"] + t["returned_kop"]
    assert c.ledger.total() == RUB(3_000_000)   # деньги не появились и не исчезли
    assert sum(s["net_kop"] for s in r["sellers"]) == t["net_spent_kop"]


def test_every_rejection_has_reason():
    c, _ = full_season()
    for e in c.journal.entries:
        if e["decision"] in ("REJECTED", "MANUAL_REVIEW"):
            assert e["rule"] and len(e["reason"]) > 10


# ---------- вспомогательное
def test_inn_checksum():
    assert is_valid_inn("0000000018") and is_valid_inn("000000000184")
    assert not is_valid_inn("0000000019") and not is_valid_inn("12345")


def test_okved_prefix_match_by_segments():
    assert okved_matches("46.71.2", "46.71")
    assert okved_matches("46.71.2", "46.71.2")
    assert not okved_matches("46.710", "46.71")
    assert not okved_matches("46.7", "46.71")
