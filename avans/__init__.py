"""Контракт целевого аванса на посевную в цифровых рублях (кейс №25, «Вектор 2026»).

Пакет разбит на маленькие модули, чтобы каждый было легко объяснить:
    money.py     — деньги в копейках и их красивый вывод
    inn.py       — проверка ИНН по контрольной сумме
    params.py    — параметры аванса из JSON (лимиты НЕ в коде)
    registry.py  — реестр проверенных продавцов и справочник ОКВЭД
    journal.py   — журнал решений с цепочкой хешей (подделку видно)
    ledger.py    — симуляция счетов цифрового рубля (деньги не появляются из воздуха)
    contract.py  — сам контракт: состояния, правила, решения
    report.py    — отчёт для банка и сверка с журналом
"""

from .contract import AdvanceContract, State
from .params import AdvanceParams, load_params
from .registry import SellerRegistry, OkvedMap

__all__ = ["AdvanceContract", "State", "AdvanceParams", "load_params",
           "SellerRegistry", "OkvedMap"]
