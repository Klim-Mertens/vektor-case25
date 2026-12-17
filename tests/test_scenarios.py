"""Шесть обязательных сценариев кейса №25 + задание со звёздочкой.

Запуск: python -m pytest
Каждый тест проверяет не только «прошло/не прошло», но и КАКОЕ правило сработало,
причину, остаток в кошельке и запись в журнале.
"""

from avans import State
from avans.scenarios import (AGRO, RUB, scenario_1, scenario_2, scenario_3, scenario_4,
                             scenario_5, scenario_6, scenario_star)


def test_1_payment_within_limit_passes():
    c, [(_, d)] = scenario_1()
    assert d.decision == "APPROVED" and d.rule == "OK"
    assert c.balance_kop == RUB(3_000_000 - 450_000)
    assert c.spent_by_cat["SEEDS"] == RUB(450_000)
    last = c.journal.entries[-1]
    assert last["op"] == "PAYMENT" and last["decision"] == "APPROVED"
    # в журнале видно, какие правила проверены
    assert {"P-01", "P-02", "P-03", "L-01", "L-02", "B-01"} <= set(last["checks_passed"])


def test_2_unknown_seller_rejected_with_reason():
    c, [(_, d)] = scenario_2()
    assert d.decision == "REJECTED" and d.rule == "P-01"
    assert "отсутствует в реестре" in d.reason
    assert c.balance_kop == RUB(3_000_000)          # деньги не ушли


def test_3_category_limit_goes_to_manual_review_and_officer_rejects():
    c, steps = scenario_3()
    first, second, review = (d for _, d in steps)
    assert first.ok
    assert second.decision == "MANUAL_REVIEW" and second.rule == "L-02"
    assert review.decision == "REJECTED" and review.rule == "R-01"
    assert c.spent_by_cat["FUEL"] == RUB(600_000)


def test_3b_officer_can_approve_over_limit():
    c, steps = scenario_3(approve=True)
    assert steps[-1][1].ok
    assert c.spent_by_cat["FUEL"] == RUB(1_000_000)
    assert "одобрил" in steps[-1][1].reason


def test_3c_policy_reject_is_a_parameter_not_code():
    """Тот же платёж, но банк выбрал в параметрах REJECT — сразу отказ."""
    c, steps = scenario_3(policy="REJECT")
    assert steps[1][1].decision == "REJECTED" and steps[1][1].rule == "L-02"
    assert not c.pending


def test_4_expiry_returns_remainder_and_builds_report():
    c, steps = scenario_4()
    late = steps[-1][1]
    assert late.decision == "REJECTED" and "срок аванса истёк" in late.reason
    assert c.state == State.CLOSED
    assert c.balance_kop == 0
    rep = c.report
    assert rep["totals"]["net_spent_kop"] == RUB(1_450_000)
    assert rep["totals"]["returned_kop"] == RUB(1_550_000)
    assert c.ledger.balance(c.BANK) == RUB(1_550_000)
    assert rep["reconciliation"]["ok"]
    # что куплено, у кого и на какую сумму
    names = {s["name"]: s["net_kop"] for s in rep["sellers"]}
    assert names["ТЕСТ ООО «Агрохимснаб»"] == RUB(700_000)
    states = [h["change"].split(":")[0] for h in rep["state_history"]]
    assert states == ["ISSUED -> ACTIVE", "ACTIVE -> EXPIRED", "EXPIRED -> RETURNED",
                      "RETURNED -> CLOSED"]


def test_5_excluded_seller_next_payment_rejected():
    c, steps = scenario_5()
    first, second, backdated = (d for _, d in steps)
    assert first.ok
    assert second.decision == "REJECTED" and second.rule == "P-02"
    assert "исключён" in second.reason
    # обход «задним числом» тоже не проходит
    assert backdated.decision == "REJECTED" and backdated.rule == "D-02"


def test_6_frozen_wallet_stops_all_operations():
    c, steps = scenario_6()
    _, pay_frozen, refund_frozen = (d for _, d in steps)
    assert c.state == State.FROZEN
    for d in (pay_frozen, refund_frozen):
        assert d.decision == "REJECTED" and d.rule == "S-01"
        assert "заморожен" in d.reason
    assert c.balance_kop == RUB(2_500_000)


def test_star_refund_goes_back_to_target_wallet():
    c, steps = scenario_star()
    pay, ok, too_much, foreign = (d for _, d in steps)
    assert pay.ok and ok.ok
    assert c.balance_kop == RUB(3_000_000 - 500_000 + 200_000)     # вернулось в ЦЕЛЕВОЙ кошелёк
    assert c.ledger.balance(f"WALLET:{c.p.advance_id}") == c.balance_kop
    assert c.spent_by_cat["FERTILIZERS"] == RUB(300_000)              # лимит категории освободился
    assert too_much.rule == "RF-03" and foreign.rule == "RF-02"
    assert c.ledger.balance(f"SELLER:{AGRO[0]}") == RUB(300_000)
