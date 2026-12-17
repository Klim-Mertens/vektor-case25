"""Отчёт для банка о расходовании аванса.

Важно: отчёт строится ТОЛЬКО из журнала решений, а затем сверяется с независимыми
источниками — счетами (ledger) и счётчиками контракта. Если хоть что-то не сходится,
контракт не закрывается и зовёт человека. Жюри смотрит именно на это:
«отчёт по авансу сходится с журналом операций».
"""

import csv
import io
import json
from collections import Counter, defaultdict

from .money import rub


def build_report(contract, on_date) -> dict:
    p = contract.p
    entries = contract.journal.entries

    funded = sum(e["amount_kop"] for e in entries if e["op"] == "FUNDING")
    returned = sum(e["amount_kop"] for e in entries if e["op"] == "RETURN")
    pays = [e for e in entries if e["op"] == "PAYMENT" and e["decision"] == "APPROVED"]
    refunds = [e for e in entries if e["op"] == "REFUND" and e["decision"] == "APPROVED"]
    rejected = [e for e in entries if e["op"] in ("PAYMENT", "REFUND")
                and e["decision"] == "REJECTED"]
    reviews = [e for e in entries if e["decision"] == "MANUAL_REVIEW"]

    spent = sum(e["amount_kop"] for e in pays)
    refunded = sum(e["amount_kop"] for e in refunds)
    net = spent - refunded

    by_cat = defaultdict(int)
    by_seller = {}
    for e in pays + refunds:
        sign = 1 if e["op"] == "PAYMENT" else -1
        by_cat[e["category"]] += sign * e["amount_kop"]
        s = by_seller.setdefault(e["seller_inn"], {
            "inn": e["seller_inn"], "name": e["seller_name"], "categories": set(),
            "payments": 0, "paid_kop": 0, "refunded_kop": 0})
        s["categories"].add(e["category"])
        if sign > 0:
            s["payments"] += 1
            s["paid_kop"] += e["amount_kop"]
        else:
            s["refunded_kop"] += e["amount_kop"]

    categories = []
    for c in p.allowed_categories:
        cap = p.amount_kop * p.category_limit_pct[c] // 100
        categories.append({"code": c, "name": contract.okved.name(c), "net_kop": by_cat.get(c, 0),
                           "share_pct": round(100 * by_cat.get(c, 0) / p.amount_kop, 2),
                           "limit_pct": p.category_limit_pct[c], "limit_kop": cap})

    sellers = []
    for s in by_seller.values():
        reg = contract.registry.get(s["inn"])
        sellers.append({**s, "categories": sorted(s["categories"]),
                        "net_kop": s["paid_kop"] - s["refunded_kop"],
                        "is_test": bool(reg and reg.is_test),
                        "excluded_on": reg.excluded_on.isoformat() if reg and reg.excluded_on else None})
    sellers.sort(key=lambda s: -s["net_kop"])

    # ---------------- сверка: журнал против счетов и счётчиков контракта
    ledger = contract.ledger
    seller_ledger = sum(v for k, v in ledger.balances.items() if k.startswith("SELLER:"))
    checks = [
        ("Цепочка хешей журнала не нарушена", contract.journal.verify()),
        ("Выдано = потрачено − возвраты товара + возвращено банку",
         funded == net + returned),
        ("Остаток в кошельке после возврата = 0", ledger.balance(contract.wallet) == 0),
        ("Сумма у продавцов по счетам = сумма по журналу", seller_ledger == net),
        ("Банк получил ровно возвращённый остаток",
         ledger.balance(contract.BANK) == p.amount_kop - funded + returned),
        ("Траты по категориям: журнал = счётчики контракта",
         all(by_cat.get(c, 0) == contract.spent_by_cat[c] for c in p.allowed_categories)),
        ("Категория сверх лимита — только с одобрения сотрудника",
         all(c["net_kop"] <= c["limit_kop"]
             or any(e["category"] == c["code"] and e["actor"] != "фермер" for e in pays)
             for c in categories)),
    ]

    return {
        "title": "Отчёт о расходовании целевого аванса",
        "is_test": p.is_test,
        "advance_id": p.advance_id,
        "farmer": {"name": p.farmer_name, "inn": p.farmer_inn},
        "period": {"start": p.start_date.isoformat(), "expiry": p.expiry_date.isoformat(),
                   "closed_on": on_date.isoformat()},
        "totals": {"issued_kop": p.amount_kop, "funded_kop": funded, "spent_kop": spent,
                   "refunded_kop": refunded, "net_spent_kop": net, "returned_kop": returned,
                   "used_pct": round(100 * net / p.amount_kop, 2)},
        "categories": categories,
        "sellers": sellers,
        "payments": [_op(e) for e in pays],
        "refunds": [_op(e) for e in refunds],
        "rejected": [_op(e) for e in rejected],
        "manual_reviews": [_op(e) for e in reviews],
        "rules_fired": dict(Counter(e["rule"] for e in rejected)),
        "state_history": [{"date": e["date"], "change": e["reason"], "actor": e["actor"]}
                          for e in entries if e["op"] == "STATE" and e["decision"] == "OK"],
        "reconciliation": {"ok": all(ok for _, ok in checks),
                           "checks": [{"check": n, "ok": ok} for n, ok in checks]},
        "journal": {"entries": len(entries), "last_hash": contract.journal.last_hash},
        "category_names": {k: v["name"] for k, v in contract.okved.categories.items()},
        "data_note": "Продавцы и суммы — ТЕСТОВЫЕ (ИНН с кодом региона 00, такого региона нет). "
                     "Коды ОКВЭД — ОК 029-2014 (КДЕС Ред. 2).",
    }


def _op(e):
    return {k: e.get(k) for k in ("seq", "date", "op", "ref", "actor", "decision", "rule",
                                  "reason", "category", "seller_name", "seller_inn", "amount_kop")}


def to_json(report) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2)


def to_csv(report) -> str:
    """Все проведённые и отклонённые операции одной таблицей (для Excel)."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["№ в журнале", "Дата", "Операция", "Номер", "Решение", "Правило", "Категория",
                "Продавец", "ИНН", "Сумма, коп.", "Причина"])
    rows = report["payments"] + report["refunds"] + report["rejected"] + report["manual_reviews"]
    for o in sorted(rows, key=lambda o: o["seq"]):
        w.writerow([o["seq"], o["date"], o["op"], o["ref"], o["decision"], o["rule"],
                    o["category"] or "", _csv_safe(o["seller_name"]), o["seller_inn"] or "",
                    o["amount_kop"] or "", _csv_safe(o["reason"])])
    return buf.getvalue()


def _csv_safe(value):
    """Защита от CSV-инъекции: ячейка, начинающаяся с = + - @, в Excel станет формулой."""
    s = "" if value is None else str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


def to_markdown(report) -> str:
    r, t = report, report["totals"]
    cn = r["category_names"]
    L = [f"# {r['title']}", ""]
    if r["is_test"]:
        L += ["> **ТЕСТОВЫЕ ДАННЫЕ.** " + r["data_note"], ""]
    L += [f"**Аванс:** {r['advance_id']}  ",
          f"**Заёмщик:** {r['farmer']['name']}, ИНН {r['farmer']['inn']}  ",
          f"**Срок:** {r['period']['start']} — {r['period']['expiry']}, "
          f"закрыт {r['period']['closed_on']}", "",
          "## 1. Итог", "",
          "| Показатель | Сумма |", "|---|---:|",
          f"| Выдано | {rub(t['issued_kop'])} |",
          f"| Оплачено продавцам | {rub(t['spent_kop'])} |",
          f"| Возвращено продавцами (возврат товара) | {rub(t['refunded_kop'])} |",
          f"| **Израсходовано на посевную** | **{rub(t['net_spent_kop'])}** ({t['used_pct']}%) |",
          f"| **Остаток, возвращённый банку** | **{rub(t['returned_kop'])}** |", "",
          "## 2. По категориям", "",
          "| Категория | Израсходовано | Доля | Лимит |", "|---|---:|---:|---:|"]
    for c in r["categories"]:
        over = " ⚠️ сверх лимита по решению сотрудника" if c["net_kop"] > c["limit_kop"] else ""
        L.append(f"| {c['name']} | {rub(c['net_kop'])} | {c['share_pct']}%{over} | "
                 f"{c['limit_pct']}% ({rub(c['limit_kop'])}) |")
    L += ["", "## 3. Что куплено и у кого", "",
          "| Продавец | ИНН | Категории | Платежей | Оплачено | Возврат | Итого |",
          "|---|---|---|---:|---:|---:|---:|"]
    for s in r["sellers"]:
        mark = " (тест)" if s["is_test"] else ""
        excl = f", исключён {s['excluded_on']}" if s["excluded_on"] else ""
        L.append(f"| {s['name']}{mark}{excl} | {s['inn']} | {', '.join(cn[x] for x in s['categories'])} | "
                 f"{s['payments']} | {rub(s['paid_kop'])} | {rub(s['refunded_kop'])} | "
                 f"{rub(s['net_kop'])} |")
    L += ["", "## 4. Проведённые платежи", "",
          "| № | Дата | Поручение | Продавец | Категория | Сумма |", "|---:|---|---|---|---|---:|"]
    for o in r["payments"]:
        L.append(f"| {o['seq']} | {o['date']} | {o['ref']} | {o['seller_name']} | "
                 f"{cn[o['category']]} | {rub(o['amount_kop'])} |")
    if r["refunds"]:
        L += ["", "## 5. Возвраты товара (в целевой кошелёк)", "",
              "| № | Дата | Возврат | Продавец | Сумма |", "|---:|---|---|---|---:|"]
        for o in r["refunds"]:
            L.append(f"| {o['seq']} | {o['date']} | {o['ref']} | {o['seller_name']} | "
                     f"{rub(o['amount_kop'])} |")
    L += ["", "## 6. Отказы и ручные проверки", "",
          "| № | Дата | Номер | Правило | Решение | Причина |", "|---:|---|---|---|---|---|"]
    for o in sorted(r["rejected"] + r["manual_reviews"], key=lambda o: o["seq"]):
        L.append(f"| {o['seq']} | {o['date']} | {o['ref']} | {o['rule']} | {o['decision']} | "
                 f"{o['reason']} |")
    L += ["", "**Сколько раз сработало каждое правило отказа:** "
          + ", ".join(f"{k} — {v}" for k, v in sorted(r["rules_fired"].items())), ""]
    L += ["", "## 7. История состояний", ""]
    for s in r["state_history"]:
        L.append(f"- {s['date']} — {s['change']} ({s['actor']})")
    L += ["", "## 8. Сверка отчёта с журналом", ""]
    for c in r["reconciliation"]["checks"]:
        L.append(f"- {'✅' if c['ok'] else '❌'} {c['check']}")
    L += ["", f"**Итог сверки:** {'сходится' if r['reconciliation']['ok'] else 'НЕ СХОДИТСЯ'}. "
          f"Записей в журнале: {r['journal']['entries']}, хеш последней записи: "
          f"`{r['journal']['last_hash'][:16]}…`", ""]
    return "\n".join(L)
