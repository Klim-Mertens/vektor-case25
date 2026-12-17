"""Симуляция счетов цифрового рубля (реальная платформа по условиям кейса не нужна).

Главное свойство: деньги только переводятся между счетами, сумма по всем счетам
не меняется. Отрицательный баланс невозможен.
"""

from .money import is_kopecks


class LedgerError(Exception):
    pass


class Ledger:
    def __init__(self):
        self.balances = {}

    def open(self, account: str, initial_kop: int = 0):
        self.balances.setdefault(account, initial_kop)

    def balance(self, account: str) -> int:
        return self.balances.get(account, 0)

    def transfer(self, src: str, dst: str, amount_kop: int):
        if not is_kopecks(amount_kop) or amount_kop <= 0:
            raise LedgerError("сумма перевода должна быть целым числом копеек > 0")
        if self.balance(src) < amount_kop:
            raise LedgerError(f"недостаточно средств на {src}")
        self.open(dst)
        self.balances[src] -= amount_kop
        self.balances[dst] += amount_kop

    def total(self) -> int:
        return sum(self.balances.values())
