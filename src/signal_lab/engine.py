"""Bar-by-bar backtest engine.

The one timing rule: a strategy sees closes up to and including bar i, and every
order it returns fills at the OPEN of bar i+1. It is never handed a later bar.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from .data import Bars


@dataclass(frozen=True)
class Costs:
    fee: float = 0.001  # fraction of notional, charged on each side
    slippage: float = 0.0005  # fraction of price, always against the trader

    def __post_init__(self) -> None:
        if not (0 <= self.fee < 0.5 and 0 <= self.slippage < 0.5):
            raise ValueError("수수료와 슬리피지는 0 이상 0.5 미만이어야 합니다")


@dataclass(frozen=True)
class Buy:
    """Spend `quote` cash in total, fee included, on lot `lot`."""

    lot: int
    quote: float


@dataclass(frozen=True)
class Sell:
    """Sell the whole of lot `lot`."""

    lot: int


@dataclass(frozen=True)
class Fill:
    bar: int
    side: str
    lot: int
    price: float
    qty: float
    fee: float
    pnl: float | None = None  # net of both fees; only on sells


@dataclass
class Account:
    cash: float
    lots: dict[int, tuple[float, float]] = field(default_factory=dict)  # lot -> (qty, cost)

    @property
    def qty(self) -> float:
        return sum(q for q, _ in self.lots.values())

    @property
    def cost(self) -> float:
        return sum(c for _, c in self.lots.values())


class Strategy(Protocol):
    def on_close(self, closes: np.ndarray, first: bool, account: Account) -> list[Buy | Sell]: ...


@dataclass(frozen=True)
class Result:
    first_bar: int
    initial_cash: float
    fills: list[Fill]
    equity: np.ndarray  # cash + inventory at close, one value per bar from first_bar
    realized: np.ndarray  # cumulative P&L of closed lots only
    account: Account
    last_close: float
    unfilled: int  # orders still waiting for a bar that does not exist

    @property
    def displayed_return(self) -> float:
        """What a bot screen shows if it counts closed lots only."""
        return float(self.realized[-1]) / self.initial_cash

    @property
    def open_pnl(self) -> float:
        """Market value of open lots minus what they cost, buy fees included."""
        return self.account.qty * self.last_close - self.account.cost

    @property
    def total_return(self) -> float:
        return float(self.equity[-1]) / self.initial_cash - 1.0

    @property
    def max_drawdown(self) -> float:
        return max_drawdown(self.equity)

    @property
    def closed(self) -> list[Fill]:
        return [f for f in self.fills if f.side == "sell"]

    @property
    def win_rate(self) -> float | None:
        """Share of closed lots with positive net P&L; None if nothing closed."""
        closed = self.closed
        return sum(f.pnl > 0 for f in closed) / len(closed) if closed else None

    @property
    def fees(self) -> float:
        return sum(f.fee for f in self.fills)


def max_drawdown(equity: np.ndarray) -> float:
    """Largest fall from a running peak, as a positive fraction."""
    equity = np.asarray(equity, dtype=float)
    peak = np.maximum.accumulate(equity)
    return float(np.max((peak - equity) / peak))


def run(
    bars: Bars,
    strategy: Strategy,
    *,
    start: str | None = None,
    cash: float = 10_000.0,
    costs: Costs = Costs(),
) -> Result:
    if not (np.isfinite(cash) and cash > 0):
        raise ValueError("초기 자금은 0보다 커야 합니다")
    first = bars.index_from(start)
    closes = bars.close.copy()
    closes.flags.writeable = False
    acct = Account(cash)
    fills: list[Fill] = []
    pending: list[Buy | Sell] = []
    equity, realized = [], []
    closed_pnl = 0.0

    for i in range(first, len(bars)):
        for order in pending:
            fill = _fill(order, i, float(bars.open[i]), acct, costs)
            if fill:
                fills.append(fill)
                closed_pnl += fill.pnl or 0.0
        equity.append(acct.cash + acct.qty * closes[i])
        realized.append(closed_pnl)
        # Bars before `first` may warm up an indicator; bars after i are never passed.
        pending = list(strategy.on_close(closes[: i + 1], i == first, acct))

    return Result(
        first, cash, fills, np.array(equity), np.array(realized), acct, float(closes[-1]), len(pending)
    )


def _fill(order: Buy | Sell, bar: int, ref: float, acct: Account, costs: Costs) -> Fill | None:
    if isinstance(order, Buy):
        quote = min(order.quote, acct.cash)
        if quote <= 1e-9:
            return None
        price = ref * (1 + costs.slippage)
        qty = quote / (price * (1 + costs.fee))
        old_qty, old_cost = acct.lots.get(order.lot, (0.0, 0.0))
        acct.lots[order.lot] = (old_qty + qty, old_cost + quote)
        acct.cash -= quote
        return Fill(bar, "buy", order.lot, price, qty, qty * price * costs.fee)
    if order.lot not in acct.lots:
        return None
    qty, cost = acct.lots.pop(order.lot)
    price = ref * (1 - costs.slippage)
    fee = qty * price * costs.fee
    proceeds = qty * price - fee
    acct.cash += proceeds
    return Fill(bar, "sell", order.lot, price, qty, fee, proceeds - cost)
