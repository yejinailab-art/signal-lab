"""Strategies. Each one only ever sees closes up to the current bar."""

from __future__ import annotations

import numpy as np

from .engine import Account, Buy, Sell


class BuyAndHold:
    """The yardstick: buy once at the first possible open, never sell."""

    name = "단순 보유"

    def on_close(self, closes, first, account):
        return [Buy(0, account.cash)] if first else []


class MovingAverageCross:
    """Hold while the fast average is above the slow one, otherwise stay in cash."""

    name = "이동평균 교차"

    def __init__(self, fast: int = 10, slow: int = 30) -> None:
        if not 1 <= fast < slow:
            raise ValueError("이동평균은 1 <= fast < slow 여야 합니다")
        self.fast, self.slow = fast, slow

    def on_close(self, closes: np.ndarray, first: bool, account: Account):
        if len(closes) < self.slow:
            return []
        above = closes[-self.fast :].mean() > closes[-self.slow :].mean()
        if above and not account.lots:
            return [Buy(0, account.cash)]
        if not above and account.lots:
            return [Sell(0)]
        return []


class Grid:
    """Long-only grid.

    [lower, upper] is cut into `cells` equal steps and cash into equal shares.
    Cell k buys once the close is at or below its lower edge, and sells once the
    close is at or above its upper edge. Below the range it simply keeps holding.
    With `width`, the range is centred on the first close it sees.
    """

    name = "그리드"

    def __init__(
        self,
        cells: int = 10,
        width: float = 0.2,
        lower: float | None = None,
        upper: float | None = None,
    ) -> None:
        if cells < 1:
            raise ValueError("그리드 칸은 1개 이상이어야 합니다")
        if (lower is None) != (upper is None):
            raise ValueError("그리드 하단과 상단은 함께 지정해야 합니다")
        if lower is not None and not 0 < lower < upper:
            raise ValueError("그리드는 0 < 하단 < 상단 이어야 합니다")
        if not 0 < width < 1:
            raise ValueError("그리드 폭은 0과 1 사이여야 합니다")
        self.cells, self.width = cells, width
        self.bounds = None if lower is None else (lower, upper)
        self.levels: np.ndarray | None = None
        self.share = 0.0

    def on_close(self, closes: np.ndarray, first: bool, account: Account):
        price = float(closes[-1])
        if first:
            lo, hi = self.bounds or (price * (1 - self.width), price * (1 + self.width))
            self.levels = np.linspace(lo, hi, self.cells + 1)
            self.share = account.cash / self.cells
        sells, buys = [], []
        for k in range(self.cells):
            if k in account.lots:
                if price >= self.levels[k + 1]:
                    sells.append(Sell(k))
            elif price <= self.levels[k]:
                buys.append(Buy(k, self.share))
        return sells + buys


class DCA:
    """Spend a fixed share of the starting cash every `every` bars until it runs out.

    With `take_profit`, everything is sold once the close is that far above the
    average cost, and buying continues on schedule.
    """

    name = "분할매수(DCA)"

    def __init__(self, every: int = 10, share: float = 0.05, take_profit: float | None = None) -> None:
        if every < 1 or not 0 < share <= 1:
            raise ValueError("DCA는 every >= 1, 0 < share <= 1 이어야 합니다")
        if take_profit is not None and take_profit <= 0:
            raise ValueError("DCA 익절 기준은 0보다 커야 합니다")
        self.every, self.share, self.take_profit = every, share, take_profit
        self.count = 0
        self.amount = 0.0

    def on_close(self, closes: np.ndarray, first: bool, account: Account):
        if first:
            self.count, self.amount = 0, account.cash * self.share
        due = self.count % self.every == 0
        self.count += 1
        if self.take_profit is not None and account.lots:
            if closes[-1] * account.qty >= account.cost * (1 + self.take_profit):
                return [Sell(0)]
        return [Buy(0, self.amount)] if due else []
