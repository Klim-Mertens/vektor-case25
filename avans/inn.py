"""Проверка ИНН по контрольным цифрам.

Алгоритм контрольной суммы ИНН публичный (используется ФНС): 10 цифр у юрлица,
12 цифр у ИП/физлица. Проверка ловит опечатки и «случайные» ИНН,
но НЕ доказывает, что организация существует: это проверяет egrul.nalog.ru.
"""

_W10 = (2, 4, 10, 3, 5, 9, 4, 6, 8)
_W12_1 = (7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
_W12_2 = (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8)


def _check_digit(digits, weights) -> int:
    return sum(d * w for d, w in zip(digits, weights)) % 11 % 10


def is_valid_inn(inn) -> bool:
    if not isinstance(inn, str) or not inn.isascii() or not inn.isdigit():
        return False  # isascii: иначе пройдут «арабские» цифры вроде '٣'
    d = [int(c) for c in inn]
    if len(d) == 10:
        return _check_digit(d[:9], _W10) == d[9]
    if len(d) == 12:
        return (_check_digit(d[:10], _W12_1) == d[10]
                and _check_digit(d[:11], _W12_2) == d[11])
    return False
