"""Paper broker: a pretend account in one SQLite file. It talks to nothing else.

Amounts are Decimal and stored as text, so cash is exact to 8 decimals.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal

UNIT = Decimal("0.00000001")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS account (
  id INTEGER PRIMARY KEY CHECK (id = 1), initial_cash TEXT NOT NULL, cash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS positions (
  symbol TEXT PRIMARY KEY, qty TEXT NOT NULL, cost TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alerts (
  id TEXT PRIMARY KEY, received_at INTEGER NOT NULL, payload TEXT NOT NULL,
  status TEXT NOT NULL, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fills (
  seq INTEGER PRIMARY KEY, alert_id TEXT NOT NULL UNIQUE REFERENCES alerts(id),
  symbol TEXT NOT NULL, side TEXT NOT NULL, qty TEXT NOT NULL, price TEXT NOT NULL,
  fee TEXT NOT NULL, pnl TEXT);
"""


def money(value: Decimal) -> Decimal:
    return value.quantize(UNIT, rounding=ROUND_HALF_EVEN)


class DuplicateAlert(Exception):
    """This idempotency key has been seen before."""


@dataclass(frozen=True)
class Order:
    alert_id: str
    symbol: str
    side: str
    qty: Decimal
    price: Decimal


class PaperBroker:
    def __init__(
        self,
        path: str,
        *,
        cash: Decimal = Decimal("10000"),
        fee: Decimal = Decimal("0.001"),
        slippage: Decimal = Decimal("0.0005"),
    ) -> None:
        if cash <= 0:
            raise ValueError("초기 자금은 0보다 커야 합니다")
        if not (0 <= fee < Decimal("0.5") and 0 <= slippage < Decimal("0.5")):
            raise ValueError("수수료와 슬리피지는 0 이상 0.5 미만이어야 합니다")
        self.fee, self.slippage = fee, slippage
        self._lock = threading.Lock()
        # One shared connection guarded by the lock; transactions are explicit.
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=5)
        self._db.executescript(_SCHEMA)
        # An existing account keeps its balance; `cash` only applies to a new file.
        self._db.execute("INSERT OR IGNORE INTO account VALUES (1, ?, ?)", (str(money(cash)),) * 2)

    def close(self) -> None:
        self._db.close()

    def submit(self, order: Order, *, received_at: int) -> dict:
        """Record the alert and fill it, all in one transaction.

        A refused order still uses up its key, so a retry cannot fill later.
        """
        with self._lock:
            db = self._db
            db.execute("BEGIN IMMEDIATE")
            try:
                if db.execute("SELECT 1 FROM alerts WHERE id = ?", (order.alert_id,)).fetchone():
                    raise DuplicateAlert(order.alert_id)
                outcome = self._fill(order)
                payload = {"symbol": order.symbol, "side": order.side,
                           "qty": str(order.qty), "price": str(order.price)}
                db.execute(
                    "INSERT INTO alerts VALUES (?, ?, ?, ?, ?)",
                    (order.alert_id, received_at, json.dumps(payload),
                     outcome["status"], outcome.get("reason", "")),
                )
                if outcome["status"] == "filled":
                    db.execute(
                        "INSERT INTO fills (alert_id, symbol, side, qty, price, fee, pnl)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (order.alert_id, order.symbol, order.side, str(order.qty),
                         outcome["price"], outcome["fee"], outcome["pnl"]),
                    )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return outcome

    def _fill(self, order: Order) -> dict:
        db = self._db
        cash = Decimal(db.execute("SELECT cash FROM account").fetchone()[0])
        row = db.execute("SELECT qty, cost FROM positions WHERE symbol = ?", (order.symbol,)).fetchone()
        held, cost = (Decimal(row[0]), Decimal(row[1])) if row else (Decimal(0), Decimal(0))
        pnl = None
        if order.side == "buy":
            price = money(order.price * (1 + self.slippage))
            fee = money(order.qty * price * self.fee)
            spend = money(order.qty * price) + fee
            if spend > cash:
                return {"status": "refused", "reason": "모의 현금이 부족합니다"}
            cash, held, cost = cash - spend, held + order.qty, cost + spend
        else:
            if order.qty > held:
                return {"status": "refused", "reason": "보유 수량보다 많이 팔 수 없습니다"}
            price = money(order.price * (1 - self.slippage))
            fee = money(order.qty * price * self.fee)
            proceeds = money(order.qty * price) - fee
            sold_cost = cost if order.qty == held else money(cost * order.qty / held)
            pnl = proceeds - sold_cost
            cash, held, cost = cash + proceeds, held - order.qty, cost - sold_cost
        db.execute("UPDATE account SET cash = ?", (str(cash),))
        if held:
            db.execute("INSERT OR REPLACE INTO positions VALUES (?, ?, ?)",
                       (order.symbol, str(held), str(cost)))
        else:
            db.execute("DELETE FROM positions WHERE symbol = ?", (order.symbol,))
        return {"status": "filled", "price": str(price), "fee": str(fee),
                "pnl": None if pnl is None else str(pnl)}

    def snapshot(self) -> dict:
        with self._lock:
            initial, cash = self._db.execute("SELECT initial_cash, cash FROM account").fetchone()
            positions = {
                s: {"qty": q, "cost": c}
                for s, q, c in self._db.execute("SELECT symbol, qty, cost FROM positions ORDER BY symbol")
            }
            fills = self._db.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
        return {"initial_cash": initial, "cash": cash, "positions": positions, "fills": fills}
