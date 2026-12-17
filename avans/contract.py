"""Контракт целевого аванса.

Как читать этот файл (от простого к сложному):
  1. State и TRANSITIONS — какие состояния бывают и какие переходы разрешены.
  2. OPERATIONS_BY_STATE — какие операции можно делать в каком состоянии.
  3. pay() — проверка платёжного поручения цепочкой правил P-xx / L-xx / ...
  4. review(), freeze(), refund(), expire() — действия людей и «по сроку».

Принцип белого списка: разрешено только то, что явно записано в таблицах.
Всё остальное — отказ с причиной и запись в журнал.
"""

import re
from dataclasses import dataclass
from datetime import date
from enum import Enum

from .journal import Journal
from .ledger import Ledger
from .money import is_kopecks, rub
from .inn import is_valid_inn


class State(str, Enum):
    ISSUED = "ISSUED"      # аванс оформлен, кошелёк создан, деньги ещё не зачислены
    ACTIVE = "ACTIVE"      # деньги в кошельке, платежи проверяются правилами
    FROZEN = "FROZEN"      # банк заморозил: все операции остановлены
    EXPIRED = "EXPIRED"    # срок истёк, платить больше нельзя
    RETURNED = "RETURNED"  # остаток вернулся банку
    CLOSED = "CLOSED"      # отчёт сформирован и сверен с журналом, аванс закрыт


# (состояние, событие) -> новое состояние. Чего нет в таблице — запрещено.
TRANSITIONS = {
    (State.ISSUED, "activate"): State.ACTIVE,
    (State.ISSUED, "expire"): State.EXPIRED,     # деньги так и не зачислили
    (State.ACTIVE, "freeze"): State.FROZEN,
    (State.FROZEN, "unfreeze"): State.ACTIVE,
    (State.ACTIVE, "expire"): State.EXPIRED,
    (State.FROZEN, "expire"): State.EXPIRED,     # остаток надёжнее вернуть банку
    (State.EXPIRED, "return_remainder"): State.RETURNED,
    (State.RETURNED, "close"): State.CLOSED,
}

# Какие операции разрешены в каком состоянии (тоже белый список)
OPERATIONS_BY_STATE = {
    State.ACTIVE: {"payment", "refund", "review"},
}

ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")  # номер поручения: без пробелов и спецсимволов
MAX_AMOUNT_KOP = 10**13                       # защита от абсурдно больших чисел


class TransitionError(Exception):
    pass


@dataclass
class Decision:
    """Ответ контракта на операцию."""
    ref: str
    decision: str      # APPROVED / REJECTED / MANUAL_REVIEW
    rule: str          # какое правило сработало последним
    reason: str        # понятная человеку причина
    journal_seq: int

    @property
    def ok(self) -> bool:
        return self.decision == "APPROVED"


class AdvanceContract:
    BANK = "BANK"

    def __init__(self, params, registry, okved_map, ledger=None):
        self.p = params
        self.registry = registry
        self.okved = okved_map
        self.journal = Journal()
        self.ledger = ledger or Ledger()
        self.wallet = f"WALLET:{params.advance_id}"
        self.ledger.open(self.BANK, params.amount_kop)  # симуляция: у банка есть сумма аванса
        self.ledger.open(self.wallet)

        self._state = State.ISSUED
        self._last_date = params.start_date
        self._seen_ids = set()           # защита от повторной отправки (U-01)
        self.payments = {}               # order_id -> проведённый платёж
        self.pending = {}                # order_id -> поручение на ручной проверке
        self.spent_by_cat = {c: 0 for c in params.allowed_categories}
        self.frozen_by = None
        self.report = None

        self._log(params.start_date, "ISSUE", params.advance_id, "банк", "OK", "ST-00",
                  f"аванс оформлен на {rub(params.amount_kop)}, срок до {params.expiry_date}")

    # ------------------------------------------------------------------ служебное
    @property
    def state(self) -> State:
        return self._state

    @property
    def balance_kop(self) -> int:
        return self.ledger.balance(self.wallet)

    def _log(self, on_date, op, ref, actor, decision, rule, reason, **extra):
        return self.journal.write(
            date=on_date.isoformat(), op=op, ref=ref, actor=actor, decision=decision,
            rule=rule, reason=reason, state=self._state.value,
            balance_kop=self.balance_kop, **extra)

    def _transition(self, event, on_date, actor, reason):
        new = TRANSITIONS.get((self._state, event))
        if new is None:
            self._log(on_date, "STATE", event, actor, "REJECTED", "ST-01",
                      f"переход '{event}' из {self._state.value} запрещён таблицей переходов")
            raise TransitionError(f"{event} из {self._state.value} запрещён")
        old = self._state
        self._state = new
        self._log(on_date, "STATE", event, actor, "OK", "ST-01",
                  f"{old.value} -> {new.value}: {reason}")

    def _decide(self, on_date, op, ref, actor, decision, rule, reason, **extra):
        e = self._log(on_date, op, ref, actor, decision, rule, reason, **extra)
        return Decision(ref, decision, rule, reason, e["seq"])

    def _check_date_order(self, d: date):
        """D-02: операции идут по времени. Нельзя «задним числом» (например,
        провести платёж датой до исключения продавца)."""
        if d < self._last_date:
            return f"дата {d} раньше последней операции {self._last_date} (запрет обратной даты)"
        return None

    def _auto_expire(self, d: date):
        """Если операция пришла после срока — контракт сам закрывает аванс."""
        if d > self.p.expiry_date and self._state in (State.ISSUED, State.ACTIVE, State.FROZEN):
            self.expire(d, actor="контракт (по сроку)")

    @staticmethod
    def _parse_date(value):
        try:
            return date.fromisoformat(value) if isinstance(value, str) else None
        except ValueError:
            return None

    # ------------------------------------------------------------------ действия банка
    def activate(self, on_date: date, officer: str):
        """Зачислить аванс в кошелёк: ISSUED -> ACTIVE."""
        self._require_officer(officer)
        if on_date < self.p.start_date or on_date > self.p.expiry_date:
            raise ValueError("активировать можно только в период действия аванса")
        self._transition("activate", on_date, officer, "аванс зачислен в целевой кошелёк")
        self.ledger.transfer(self.BANK, self.wallet, self.p.amount_kop)
        self._last_date = on_date
        self._log(on_date, "FUNDING", self.p.advance_id, officer, "OK", "ST-02",
                  f"зачислено {rub(self.p.amount_kop)}", amount_kop=self.p.amount_kop)

    def freeze(self, on_date: date, officer: str, reason: str):
        """Сценарий 6: заморозка по подозрению в мошенничестве."""
        self._require_officer(officer)
        self._auto_expire(on_date)
        self._transition("freeze", on_date, officer, f"заморозка: {reason}")
        self.frozen_by = officer
        self._last_date = max(self._last_date, on_date)

    def unfreeze(self, on_date: date, officer: str, reason: str):
        """Разморозка — только другим сотрудником (принцип «четырёх глаз»)."""
        self._require_officer(officer)
        if officer == self.frozen_by:
            self._log(on_date, "STATE", "unfreeze", officer, "REJECTED", "ST-03",
                      "разморозить должен другой сотрудник, не тот, кто заморозил")
            raise PermissionError("принцип четырёх глаз: нужен второй сотрудник")
        self._auto_expire(on_date)
        self._transition("unfreeze", on_date, officer, f"разморозка: {reason}")
        self.frozen_by = None
        self._last_date = max(self._last_date, on_date)

    def exclude_seller(self, inn: str, on_date: date, reason: str, officer: str):
        """Банк исключает продавца из реестра проверенных (сценарий 5)."""
        self._require_officer(officer)
        if self.registry.get(inn) is None:
            raise KeyError(f"продавца {inn} нет в реестре")
        self.registry.exclude(inn, on_date, reason, officer)
        self._log(on_date, "REGISTRY", inn, officer, "OK", "P-02",
                  f"продавец исключён из реестра проверенных: {reason}")
        self._last_date = max(self._last_date, on_date)

    @staticmethod
    def _require_officer(officer):
        if not isinstance(officer, str) or not officer.strip():
            raise ValueError("нужно указать сотрудника банка")

    # ------------------------------------------------------------------ платёж
    def pay(self, order: dict) -> Decision:
        """Проверить платёжное поручение фермера и провести или отклонить его.

        order = {"order_id", "seller_name", "seller_inn", "category", "amount_kop", "date"}
        """
        ref = str(order.get("order_id", "?"))[:64] if isinstance(order, dict) else "?"

        # V-01. Входные данные: сначала форма, потом смысл
        err, d = self._validate_order(order)
        if err:
            return self._decide(self._last_date, "PAYMENT", ref, "фермер", "REJECTED", "V-01",
                                f"некорректное поручение: {err}")

        self._auto_expire(d)
        return self._run_payment_checks(order, d, actor="фермер")

    def _validate_order(self, o):
        if not isinstance(o, dict):
            return "поручение должно быть словарём", None
        required = ("order_id", "seller_name", "seller_inn", "category", "amount_kop", "date")
        missing = [k for k in required if k not in o]
        if missing:
            return f"нет полей {missing}", None
        if not isinstance(o["order_id"], str) or not ID_RE.match(o["order_id"]):
            return "номер поручения: 1–64 символа, латиница, цифры, '-', '_'", None
        if not isinstance(o["seller_name"], str) or not 0 < len(o["seller_name"]) <= 200:
            return "название продавца: строка 1–200 символов", None
        if not is_valid_inn(o["seller_inn"]):
            return f"ИНН продавца {o['seller_inn']!r} не проходит проверку контрольной суммы", None
        if not isinstance(o["category"], str) or o["category"] not in self.okved.categories:
            return f"неизвестная категория {o['category']!r}", None
        a = o["amount_kop"]
        if not is_kopecks(a):
            return "сумма должна быть целым числом копеек (не float, не строка)", None
        if not 0 < a <= MAX_AMOUNT_KOP:
            return "сумма должна быть больше нуля", None
        d = self._parse_date(o["date"])
        if d is None:
            return "дата должна быть в формате ГГГГ-ММ-ДД", None
        return None, d

    def _payment_rules(self, o, d, check_date, skip):
        """Правила по порядку. Каждое возвращает причину отказа или None.
        Порядок важен: сначала дешёвые и «жёсткие» проверки, лимиты в конце."""
        cat, amount = o["category"], o["amount_kop"]
        seller = self.registry.get(o["seller_inn"])
        limit_pct = self.p.category_limit_pct.get(cat)

        def share_rule():
            new_total = self.spent_by_cat[cat] + amount
            # Сравниваем в целых числах: new_total / amount <= pct / 100
            if new_total * 100 > limit_pct * self.p.amount_kop:
                cap = self.p.amount_kop * limit_pct // 100
                return (f"доля категории «{self.okved.name(cat)}» превысит лимит {limit_pct}% "
                        f"({rub(cap)}): уже {rub(self.spent_by_cat[cat])}, платёж {rub(amount)}")
            return None

        return [
            ("U-01", "номер поручения уникален",
             lambda: f"поручение {o['order_id']} уже обрабатывалось (повтор)"
             if o["order_id"] in self._seen_ids else None),
            ("S-01", "кошелёк в состоянии ACTIVE",
             lambda: None if "payment" in OPERATIONS_BY_STATE.get(self._state, ())
             else self._state_reason()),
            ("D-01", "дата в сроке аванса",
             lambda: None if self.p.start_date <= d <= self.p.expiry_date
             else f"дата {d} вне срока аванса {self.p.start_date}…{self.p.expiry_date}"),
            ("D-02", "нет обратной даты", lambda: self._check_date_order(d)),
            ("C-01", "категория разрешена параметрами аванса",
             lambda: None if cat in self.p.allowed_categories
             else f"категория «{self.okved.name(cat)}» не разрешена для этого аванса"),
            ("P-01", "продавец в реестре проверенных",
             lambda: None if seller is not None
             else f"продавец ИНН {o['seller_inn']} отсутствует в реестре проверенных продавцов"),
            ("P-02", "продавец не исключён",
             lambda: None if seller.excluded_on is None or check_date < seller.excluded_on
             else f"продавец {seller.name} исключён из реестра {seller.excluded_on}: "
                  f"{seller.exclusion_reason}"),
            ("P-03", "ОКВЭД продавца соответствует категории",
             lambda: None if self.okved.seller_fits(seller.okved, cat)
             else f"у продавца нет кода ОКВЭД для категории «{self.okved.name(cat)}» "
                  f"(есть: {', '.join(seller.okved)})"),
            ("L-01", "не больше лимита разового платежа",
             lambda: None if amount <= self.p.max_single_payment_kop
             else f"сумма {rub(amount)} больше лимита разового платежа "
                  f"{rub(self.p.max_single_payment_kop)}"),
            ("B-01", "хватает средств",
             lambda: None if amount <= self.balance_kop
             else f"недостаточно средств: остаток {rub(self.balance_kop)}, платёж {rub(amount)}"),
            ("L-02", "доля категории в лимите", share_rule),
        ]

    def _state_reason(self):
        if self._state == State.FROZEN:
            return "кошелёк заморожен банком: все операции остановлены"
        if self._state in (State.EXPIRED, State.RETURNED, State.CLOSED):
            return (f"срок аванса истёк {self.p.expiry_date}, аванс в состоянии "
                    f"{self._state.value}: платежи больше не принимаются")
        return f"операции невозможны в состоянии {self._state.value}"

    def _run_payment_checks(self, o, d, actor, check_date=None, skip=(), reviewer=None):
        check_date = check_date or d
        passed = []
        info = dict(amount_kop=o["amount_kop"], category=o["category"],
                    seller_inn=o["seller_inn"], seller_name=o["seller_name"])
        for rule_id, _title, fn in self._payment_rules(o, d, check_date, skip):
            if rule_id in skip:
                continue
            reason = fn()
            if reason is None:
                passed.append(rule_id)
                continue
            self._seen_ids.add(o["order_id"])
            if rule_id == "L-02" and self.p.over_category_limit_action == "MANUAL_REVIEW":
                self.pending[o["order_id"]] = dict(o)
                self._last_date = max(self._last_date, d)
                return self._decide(d, "PAYMENT", o["order_id"], actor, "MANUAL_REVIEW", rule_id,
                                    reason + " — передано сотруднику банка на ручную проверку",
                                    checks_passed=passed, **info)
            return self._decide(check_date, "PAYMENT", o["order_id"], actor, "REJECTED", rule_id,
                                reason, checks_passed=passed, **info)

        # Все правила пройдены — переводим деньги продавцу
        self._seen_ids.add(o["order_id"])
        self.ledger.transfer(self.wallet, f"SELLER:{o['seller_inn']}", o["amount_kop"])
        self.spent_by_cat[o["category"]] += o["amount_kop"]
        self.payments[o["order_id"]] = {**o, "refunded_kop": 0, "approved_by": reviewer}
        self._last_date = max(self._last_date, check_date)
        okved = self.okved.seller_fits(self.registry.get(o["seller_inn"]).okved, o["category"])
        why = f"все правила пройдены; ОКВЭД {okved}" + (f"; одобрил {reviewer}" if reviewer else "")
        return self._decide(check_date, "PAYMENT", o["order_id"], actor, "APPROVED", "OK",
                            why, checks_passed=passed, **info)

    # ------------------------------------------------------------------ ручная проверка
    def review(self, order_id: str, officer: str, approve: bool, comment: str, on_date: date):
        """Решение сотрудника по платежу, отложенному правилом L-02."""
        self._require_officer(officer)
        self._auto_expire(on_date)
        if order_id not in self.pending:
            return self._decide(on_date, "REVIEW", order_id, officer, "REJECTED", "R-01",
                                "нет такого поручения на ручной проверке")
        if "review" not in OPERATIONS_BY_STATE.get(self._state, ()):
            return self._decide(on_date, "REVIEW", order_id, officer, "REJECTED", "S-01",
                                self._state_reason() + "; решение отложено")
        o = self.pending.pop(order_id)
        if not approve:
            self._last_date = max(self._last_date, on_date)
            return self._decide(on_date, "PAYMENT", order_id, officer, "REJECTED", "R-01",
                                f"отклонено сотрудником: {comment}", amount_kop=o["amount_kop"],
                                category=o["category"], seller_inn=o["seller_inn"],
                                seller_name=o["seller_name"])
        # Одобрение не отменяет остальные правила: перепроверяем всё, кроме лимита доли.
        # Продавца проверяем на дату решения — вдруг его успели исключить.
        self._seen_ids.discard(order_id)
        return self._run_payment_checks(o, self._parse_date(o["date"]), actor=officer,
                                        check_date=on_date, skip=("L-02", "D-01", "D-02"),
                                        reviewer=f"{officer} ({comment})")

    # ------------------------------------------------------------------ возврат товара (*)
    def refund(self, r: dict) -> Decision:
        """Задание со звёздочкой: продавец вернул деньги за товар.
        Деньги идут обратно в ЦЕЛЕВОЙ кошелёк, а не на обычный счёт фермера.

        r = {"refund_id", "original_order_id", "seller_inn", "amount_kop", "date"}
        """
        ref = str(r.get("refund_id", "?"))[:64] if isinstance(r, dict) else "?"
        need = ("refund_id", "original_order_id", "seller_inn", "amount_kop", "date")
        if not isinstance(r, dict) or any(k not in r for k in need):
            return self._decide(self._last_date, "REFUND", ref, "продавец", "REJECTED", "V-01",
                                f"некорректный возврат: нужны поля {need}")
        d = self._parse_date(r["date"])
        if (d is None or not isinstance(r["refund_id"], str) or not ID_RE.match(r["refund_id"])
                or not is_kopecks(r["amount_kop"]) or r["amount_kop"] <= 0):
            return self._decide(self._last_date, "REFUND", ref, "продавец", "REJECTED", "V-01",
                                "некорректный возврат: проверьте номер, дату и сумму в копейках")
        self._auto_expire(d)
        orig = self.payments.get(r["original_order_id"])
        left = orig["amount_kop"] - orig["refunded_kop"] if orig else 0
        info = dict(amount_kop=r["amount_kop"], original=r["original_order_id"],
                    seller_inn=r["seller_inn"])
        rules = [
            ("U-01", None if r["refund_id"] not in self._seen_ids
             else f"возврат {r['refund_id']} уже обрабатывался"),
            ("S-01", None if "refund" in OPERATIONS_BY_STATE.get(self._state, ())
             else self._state_reason() + "; возврат принимается банком вручную"),
            ("D-02", self._check_date_order(d)),
            ("RF-01", None if orig else f"нет проведённого платежа {r['original_order_id']}"),
            ("RF-02", None if orig and orig["seller_inn"] == r["seller_inn"]
             else "вернуть деньги может только тот продавец, которому платили"),
            ("RF-03", None if r["amount_kop"] <= left
             else f"возврат {rub(r['amount_kop'])} больше невозвращённой части {rub(left)}"),
        ]
        for rule_id, reason in rules:
            if reason:
                self._seen_ids.add(r["refund_id"])
                return self._decide(d, "REFUND", r["refund_id"], "продавец", "REJECTED",
                                    rule_id, reason, **info)
        self._seen_ids.add(r["refund_id"])
        self.ledger.transfer(f"SELLER:{r['seller_inn']}", self.wallet, r["amount_kop"])
        orig["refunded_kop"] += r["amount_kop"]
        self.spent_by_cat[orig["category"]] -= r["amount_kop"]  # лимит категории освобождается
        self._last_date = max(self._last_date, d)
        return self._decide(d, "REFUND", r["refund_id"], "продавец", "APPROVED", "OK",
                            f"возврат по {r['original_order_id']} зачислен в целевой кошелёк",
                            category=orig["category"], seller_name=orig["seller_name"], **info)

    # ------------------------------------------------------------------ окончание срока
    def expire(self, on_date: date, actor="контракт (по сроку)"):
        """Сценарий 4: срок истёк -> вернуть остаток -> отчёт -> закрыть."""
        if on_date <= self.p.expiry_date:
            raise ValueError("срок ещё не истёк")
        self._transition("expire", on_date, actor, f"срок аванса истёк {self.p.expiry_date}")
        for order_id, o in list(self.pending.items()):  # незакрытые ручные проверки снимаем
            self.pending.pop(order_id)
            self._decide(on_date, "PAYMENT", order_id, actor, "REJECTED", "R-02",
                         "срок аванса истёк до решения сотрудника", amount_kop=o["amount_kop"],
                         category=o["category"], seller_inn=o["seller_inn"],
                         seller_name=o["seller_name"])
        remainder = self.balance_kop
        if remainder > 0:
            self.ledger.transfer(self.wallet, self.BANK, remainder)
        self._transition("return_remainder", on_date, actor,
                         f"остаток {rub(remainder)} возвращён банку")
        self._log(on_date, "RETURN", self.p.advance_id, actor, "OK", "E-01",
                  f"возврат остатка {rub(remainder)}", amount_kop=remainder)
        self._last_date = max(self._last_date, on_date)

        from .report import build_report  # импорт здесь, чтобы не было цикла модулей
        self.report = build_report(self, on_date)
        if self.report["reconciliation"]["ok"]:
            self._transition("close", on_date, actor, "отчёт сформирован, сверка с журналом сошлась")
            # отчёт собран до закрытия — дописываем в него сам факт закрытия
            self.report["state_history"].append(
                {"date": on_date.isoformat(), "change": "RETURNED -> CLOSED: отчёт сверен",
                 "actor": actor})
        else:
            self._log(on_date, "STATE", "close", actor, "REJECTED", "E-02",
                      "сверка отчёта с журналом НЕ сошлась — нужен сотрудник банка")
        self.report["final_state"] = self._state.value
        return self.report
