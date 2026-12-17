"""Демо для защиты: прогон 6 сценариев кейса и задания со звёздочкой.

Запуск:
    python3 demo.py            # все сценарии по очереди
    python3 demo.py 3          # только сценарий 3 (или star — звёздочка)
    python3 demo.py season     # полный сезон + отчёт для банка в папку out/
"""

import sys
from pathlib import Path

from avans import report as R
from avans.money import rub
from avans.scenarios import ALL, full_season

COLORS = {"APPROVED": "\033[92m", "REJECTED": "\033[91m", "MANUAL_REVIEW": "\033[93m"}
ICONS = {"APPROVED": "✅ ПРОВЕДЁН", "REJECTED": "⛔ ОТКАЗ", "MANUAL_REVIEW": "🟡 НА ПРОВЕРКУ"}
RESET = "\033[0m" if sys.stdout.isatty() else ""
if not sys.stdout.isatty():          # в файле/Colab без цветовых кодов
    COLORS = {k: "" for k in COLORS}


def show(key):
    title, fn = ALL[key]
    c, steps = fn()
    print(f"\n══ Сценарий {key}. {title} ══")
    for text, d in steps:
        print(f"  • {text}")
        print(f"    {COLORS[d.decision]}{ICONS[d.decision]}{RESET}  правило {d.rule}: {d.reason}")
    print(f"  Состояние: {c.state.value} | остаток в кошельке: {rub(c.balance_kop)} | "
          f"записей в журнале: {len(c.journal.entries)} | журнал цел: {c.journal.verify()}")
    if c.report:
        t = c.report["totals"]
        print(f"  Отчёт: израсходовано {rub(t['net_spent_kop'])}, возвращено банку "
              f"{rub(t['returned_kop'])}, сверка: "
              f"{'сходится' if c.report['reconciliation']['ok'] else 'НЕ сходится'}")


def season(out_dir="out"):
    c, _ = full_season()
    out = Path(out_dir)
    out.mkdir(exist_ok=True)
    (out / "bank_report.md").write_text(R.to_markdown(c.report), encoding="utf-8")
    (out / "bank_report.json").write_text(R.to_json(c.report), encoding="utf-8")
    # utf-8-sig: чтобы Excel на Mac/Windows правильно открыл кириллицу
    (out / "operations.csv").write_text(R.to_csv(c.report), encoding="utf-8-sig")
    print(R.to_markdown(c.report))
    print(f"\nФайлы отчёта сохранены в папку {out.resolve()}")


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else "all"
    if arg == "star":   # звёздочку в терминале неудобно писать: * раскрывается в список файлов
        arg = "*"
    if arg == "season":
        season()
    elif arg in ALL:
        show(arg)
    elif arg == "all":
        for k in ALL:
            show(k)
    else:
        sys.exit(f"Неизвестный аргумент {arg!r}. Варианты: {', '.join(ALL)}, all, season")
