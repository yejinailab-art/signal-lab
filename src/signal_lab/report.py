"""Plain-text tables, JSON dumps and the optional chart."""

from __future__ import annotations

import unicodedata

from .data import Bars
from .engine import Result

DISCLAIMER = "모의 학습용입니다. 투자 조언이 아니며, 합성 데이터 결과는 실제 수익과 무관합니다."


def pct(x: float | None, signed: bool = True) -> str:
    if x is None:
        return "해당 없음"
    text = f"{x * 100:+.2f}%" if signed else f"{x * 100:.2f}%"
    return text.replace("+0.00%", "0.00%").replace("-0.00%", "0.00%")


def table(rows: list[list[str]]) -> str:
    """Align columns, counting Korean characters as two cells wide."""

    def width(text: str) -> int:
        return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)

    widths = [max(width(r[i]) for r in rows) for i in range(len(rows[0]))]
    lines = []
    for n, row in enumerate(rows):
        cells = [row[0] + " " * (widths[0] - width(row[0]))]
        cells += [" " * (w - width(c)) + c for c, w in zip(row[1:], widths[1:])]
        lines.append("  ".join(cells).rstrip())
        if n == 0:
            lines.append("-" * (sum(widths) + 2 * (len(widths) - 1)))
    return "\n".join(lines)


def result_table(columns: list[tuple[str, Result]]) -> str:
    rows = [["항목"] + [name for name, _ in columns]]
    for label, get in (
        ("실제 총손익", lambda r: pct(r.total_return)),
        ("  닫힌 거래 손익", lambda r: pct(r.displayed_return)),
        ("  열린 재고 평가손익", lambda r: pct(r.open_pnl / r.initial_cash)),
        ("최대 낙폭(MDD)", lambda r: pct(-r.max_drawdown)),
        ("체결 수", lambda r: str(len(r.fills))),
        ("닫힌 거래 수", lambda r: str(len(r.closed))),
        ("승률(닫힌 거래)", lambda r: pct(r.win_rate, signed=False)),
        ("낸 수수료", lambda r: f"{r.fees:,.2f}"),
    ):
        rows.append([label] + [get(r) for _, r in columns])
    return table(rows)


def to_dict(bars: Bars, result: Result) -> dict:
    n = result.first_bar
    return {
        "simulated": True,
        "ts": [str(t) for t in bars.ts[n:]],
        "open": bars.open[n:].tolist(),
        "close": bars.close[n:].tolist(),
        "equity": result.equity.tolist(),
        "realized": result.realized.tolist(),
        "fills": [
            {"i": f.bar - n, "side": f.side, "lot": f.lot, "price": f.price,
             "qty": f.qty, "fee": f.fee, "pnl": f.pnl}
            for f in result.fills
        ],
        "summary": {
            "initial_cash": result.initial_cash,
            "displayed_return": result.displayed_return,
            "open_return": result.open_pnl / result.initial_cash,
            "total_return": result.total_return,
            "max_drawdown": result.max_drawdown,
            "fills": len(result.fills),
            "closed": len(result.closed),
            "win_rate": result.win_rate,
            "fees": result.fees,
        },
    }


def plot(path: str, bars: Bars, result: Result, hold: Result) -> None:
    try:
        import matplotlib
    except ImportError:
        raise ValueError("--plot에는 matplotlib이 필요합니다: pip install matplotlib") from None
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    n = result.first_bar
    ts = bars.ts[n:]
    fig, (top, bottom) = plt.subplots(2, 1, figsize=(10, 7), sharex=True, layout="constrained")
    top.plot(ts, bars.close[n:], color="#14212B", lw=1.5)
    for side, mark, color in (("buy", "^", "#2459D6"), ("sell", "v", "#E0621B")):
        hits = [f for f in result.fills if f.side == side]
        top.scatter([bars.ts[f.bar] for f in hits], [f.price for f in hits],
                    marker=mark, color=color, s=40, label=side, zorder=3)
    top.set_ylabel("price")
    top.legend(frameon=False)
    for name, series, color, style in (
        ("closed trades only", result.realized / result.initial_cash, "#8795A1", "--"),
        ("total P&L", result.equity / result.initial_cash - 1, "#14212B", "-"),
        ("buy and hold", hold.equity / hold.initial_cash - 1, "#2459D6", "-"),
    ):
        bottom.plot(ts, series * 100, style, color=color, lw=1.5, label=name)
    bottom.set_ylabel("% of starting cash")
    bottom.legend(frameon=False)
    fig.suptitle("Simulation only - not investment advice")
    fig.savefig(path, dpi=140)
    plt.close(fig)
