"""Hand-computed backtest cases. Numbers in comments are worked out on paper."""

import numpy as np
import pytest

from signal_lab.data import REGIMES, Bars, synthetic
from signal_lab.engine import Buy, Costs, Sell, max_drawdown, run
from signal_lab.strategies import DCA, BuyAndHold, Grid, MovingAverageCross

FREE = Costs(0, 0)


def bars(opens, closes=None):
    o = np.array(opens, dtype=float)
    c = np.array(closes if closes is not None else opens, dtype=float)
    ts = np.datetime64("2024-01-01", "s") + np.arange(len(o)) * np.timedelta64(86_400, "s")
    return Bars(ts, o, np.maximum(o, c), np.minimum(o, c), c)


class Script:
    """Replays a fixed list of orders by bar number."""

    def __init__(self, orders):
        self.orders = orders

    def on_close(self, closes, first, account):
        return self.orders.get(len(closes) - 1, [])


def test_order_fills_at_next_open_not_signal_close():
    r = run(bars([10, 20, 30], [11, 21, 31]), Script({0: [Buy(0, 100)]}), cash=100, costs=FREE)
    assert [(f.bar, f.price, f.qty) for f in r.fills] == [(1, 20.0, 5.0)]
    assert r.equity.tolist() == [100, 105, 155]  # 5 units at closes 21 and 31


def test_fee_and_slippage_by_hand():
    # Buy: open 100, 1% slippage -> 101. Spend 1020.10 with 1% fee included:
    #   qty = 1020.10 / (101 * 1.01) = 10, fee = 10 * 101 * 0.01 = 10.10
    # Sell: open 200, 1% slippage -> 198. Gross 1980, fee 19.80, net 1960.20.
    r = run(bars([100, 100, 200]), Script({0: [Buy(0, 1020.10)], 1: [Sell(0)]}),
            cash=2000, costs=Costs(0.01, 0.01))
    buy, sell = r.fills
    assert (buy.price, buy.qty, buy.fee) == pytest.approx((101, 10, 10.10))
    assert (sell.price, sell.qty, sell.fee) == pytest.approx((198, 10, 19.80))
    assert sell.pnl == pytest.approx(1960.20 - 1020.10)
    assert r.account.cash == pytest.approx(2000 - 1020.10 + 1960.20)
    assert r.fees == pytest.approx(29.90)


def test_buy_is_capped_by_cash_and_unknown_lot_sell_is_ignored():
    r = run(bars([10, 10, 10]), Script({0: [Buy(0, 999), Sell(5)]}), cash=100, costs=FREE)
    assert len(r.fills) == 1 and r.account.cash == 0 and r.account.qty == 10


def test_order_on_last_bar_stays_unfilled():
    r = run(bars([10, 10]), Script({1: [Buy(0, 50)]}), cash=100, costs=FREE)
    assert r.fills == [] and r.unfilled == 1


def test_max_drawdown_by_hand():
    # Peak 120 -> trough 90 is 25%; the later 130 -> 104 is only 20%.
    assert max_drawdown(np.array([100, 120, 90, 130, 104])) == pytest.approx(0.25)
    assert max_drawdown(np.array([100, 101, 102])) == 0


def test_win_rate_by_hand():
    # Lot 0: 10 -> 12 wins. Lot 1: 12 -> 9 loses.
    r = run(bars([10, 10, 12, 9]),
            Script({0: [Buy(0, 50)], 1: [Sell(0), Buy(1, 50)], 2: [Sell(1)]}), cash=100, costs=FREE)
    assert [f.pnl for f in r.closed] == pytest.approx([10, -12.5])
    assert r.win_rate == 0.5
    assert run(bars([10, 10, 12]), BuyAndHold()).win_rate is None


def test_start_date_sets_first_bar_and_cash():
    b = bars([10, 20, 40, 80])
    r = run(b, BuyAndHold(), start="2024-01-02", cash=100, costs=FREE)
    assert r.first_bar == 1 and len(r.equity) == 3
    assert r.fills[0].bar == 2 and r.total_return == pytest.approx(1.0)  # 40 -> 80
    with pytest.raises(ValueError):
        run(b, BuyAndHold(), start="2024-01-04")  # no next open left


def test_ma_cross_by_hand():
    # fast=1, slow=2: hold while the close is above the previous close.
    # closes 10 11 12 9 8 -> long signal at bar 1, exit signal at bar 3.
    r = run(bars([10, 10, 11, 12, 9], [10, 11, 12, 9, 8]), MovingAverageCross(1, 2), cash=110, costs=FREE)
    assert [(f.bar, f.side, f.price) for f in r.fills] == [(2, "buy", 11), (4, "sell", 9)]
    assert r.account.cash == pytest.approx(90)


def test_ma_uses_bars_before_start_as_warm_up_only():
    r = run(bars([10, 11, 12, 13, 14]), MovingAverageCross(1, 3), start="2024-01-03", costs=FREE)
    assert r.fills[0].bar == 3


def test_grid_by_hand():
    # Range 80..120 in 4 cells: edges 80 90 100 110 120, 25 cash per cell.
    # close 100 -> cells 2 (100-110) and 3 (110-120) buy at the next open, 100.
    # close 110 -> cell 2 sells at 110: 0.25 * 10 = 2.5 profit.
    # close  90 -> cells 1 and 2 buy at 90.   close 60 -> cell 0 buys at 60.
    r = run(bars([100, 100, 110, 90, 60], [100, 110, 90, 60, 60]),
            Grid(4, lower=80, upper=120), cash=100, costs=FREE)
    assert [(f.bar, f.side, f.lot, f.price) for f in r.fills] == [
        (1, "buy", 2, 100), (1, "buy", 3, 100), (2, "sell", 2, 110),
        (3, "buy", 1, 90), (3, "buy", 2, 90), (4, "buy", 0, 60),
    ]
    qty = 25 / 100 + 25 / 90 + 25 / 90 + 25 / 60
    assert r.displayed_return == pytest.approx(0.025)
    assert r.account.cash == pytest.approx(2.5)
    assert r.open_pnl == pytest.approx(qty * 60 - 100)
    assert r.total_return == pytest.approx((2.5 + qty * 60) / 100 - 1)
    assert r.displayed_return > 0 > r.total_return  # the whole point of `compare`


def test_dca_by_hand():
    r = run(bars([10, 10, 20, 20, 40]), DCA(every=2, share=0.25), cash=100, costs=FREE)
    assert [(f.bar, f.price, f.qty) for f in r.fills] == [(1, 10, 2.5), (3, 20, 1.25)]
    assert r.equity[-1] == pytest.approx(50 + 3.75 * 40)


def test_dca_take_profit_sells_everything():
    r = run(bars([10, 10, 12, 12]), DCA(every=10, share=0.5, take_profit=0.2), cash=100, costs=FREE)
    assert [f.side for f in r.fills] == ["buy", "sell"]
    assert r.fills[-1].pnl == pytest.approx(10) and not r.account.lots


STRATEGIES = {
    "ma": lambda: MovingAverageCross(5, 20),
    "grid": lambda: Grid(8, 0.15),
    "dca": lambda: DCA(7, 0.1, 0.08),
    "hold": BuyAndHold,
}


@pytest.mark.parametrize("name", STRATEGIES)
@pytest.mark.parametrize("regime", REGIMES)
def test_changing_the_future_never_changes_the_past(name, regime):
    base = synthetic(regime, bars=150, seed=3)
    before = run(base, STRATEGIES[name]())
    for cut in (2, 21, 60, 100, 149):
        cols = [getattr(base, c).copy() for c in ("open", "high", "low", "close")]
        for col in cols:
            col[cut:] *= 3.7  # a very different future from bar `cut` on
        after = run(Bars(base.ts, *cols), STRATEGIES[name]())
        assert [f for f in after.fills if f.bar < cut] == [f for f in before.fills if f.bar < cut]
        assert np.array_equal(after.equity[:cut], before.equity[:cut])


def test_strategy_is_never_handed_a_later_bar():
    b, seen = bars(range(10, 20)), []

    class Spy:
        def on_close(self, closes, first, account):
            seen.append((len(closes), float(closes[-1])))
            with pytest.raises(ValueError):
                closes[0] = 1  # read-only
            return []

    run(b, Spy())
    assert seen == [(i + 1, 10.0 + i) for i in range(10)]


@pytest.mark.parametrize("regime", REGIMES)
@pytest.mark.parametrize("seed", range(20))
def test_grid_conserves_cash_plus_inventory(regime, seed):
    b = synthetic(regime, seed=seed)
    r = run(b, Grid(), cash=10_000)
    # Rebuild cash and inventory from the fill list alone.
    cash, qty = 10_000.0, 0.0
    for f in r.fills:
        sign = 1 if f.side == "buy" else -1
        cash -= sign * f.qty * f.price + f.fee
        qty += sign * f.qty
    assert cash == pytest.approx(r.account.cash, abs=1e-6)
    assert qty == pytest.approx(r.account.qty, abs=1e-9)
    assert r.equity[-1] == pytest.approx(cash + qty * b.close[-1], abs=1e-6)
    # Displayed profit + open inventory P&L = true total, always.
    assert r.displayed_return + r.open_pnl / 10_000 == pytest.approx(r.total_return, abs=1e-9)
    assert r.account.cash >= -1e-6


@pytest.mark.parametrize("make", [
    lambda: MovingAverageCross(5, 5), lambda: Grid(0), lambda: Grid(3, lower=5, upper=4),
    lambda: Grid(3, lower=5), lambda: DCA(0), lambda: DCA(1, 2), lambda: Costs(-0.1), lambda: Costs(0, 0.9),
])
def test_bad_settings_are_rejected(make):
    with pytest.raises(ValueError):
        make()
