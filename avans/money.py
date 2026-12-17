"""Деньги храним ТОЛЬКО в целых копейках (int).

Почему не float: 0.1 + 0.2 == 0.30000000000000004, а у банка копейки должны сходиться.
"""


def is_kopecks(value) -> bool:
    """True, если value — целое число копеек.

    Типичная ошибка: в Python bool — подкласс int, поэтому True прошло бы как 1 копейка.
    Отсекаем bool явно.
    """
    return isinstance(value, int) and not isinstance(value, bool)


def rub(kop: int) -> str:
    """1234567 -> '12 345,67 ₽' (для отчётов и демо)."""
    sign = "-" if kop < 0 else ""
    kop = abs(kop)
    rubles, k = divmod(kop, 100)
    return f"{sign}{rubles:,}".replace(",", " ") + f",{k:02d} ₽"
