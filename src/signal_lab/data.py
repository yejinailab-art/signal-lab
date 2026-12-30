"""Price bars: a seeded synthetic generator and a strict CSV importer."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, timezone

import numpy as np

REGIMES = ("range", "trend", "crash")


@dataclass(frozen=True)
class Bars:
    """OHLC bars. `ts` is datetime64[s] in UTC and strictly increasing."""

    ts: np.ndarray
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray

    def __post_init__(self) -> None:
        n = len(self.ts)
        if n < 2:
            raise ValueError("봉이 최소 2개 필요합니다")
        for name in ("open", "high", "low", "close"):
            col = getattr(self, name)
            if len(col) != n:
                raise ValueError(f"{name} 길이가 시간 열과 다릅니다")
            if not np.all(np.isfinite(col)) or np.any(col <= 0):
                raise ValueError(f"{name}에 0 이하이거나 숫자가 아닌 값이 있습니다")
        if np.any(np.diff(self.ts).astype("int64") <= 0):
            raise ValueError("시간은 중복 없이 오름차순이어야 합니다")
        if np.any(self.high < np.maximum(self.open, self.close)) or np.any(
            self.low > np.minimum(self.open, self.close)
        ):
            raise ValueError("고가/저가가 시가·종가 범위를 벗어납니다")

    def __len__(self) -> int:
        return len(self.ts)

    def index_from(self, start: str | None) -> int:
        """First bar at or after `start` (ISO date or datetime)."""
        if start is None:
            return 0
        i = int(np.searchsorted(self.ts, _parse_time(start), side="left"))
        if i >= len(self) - 1:
            raise ValueError(f"시작일 {start} 이후의 봉이 부족합니다")
        return i


def synthetic(regime: str, *, bars: int = 360, seed: int = 42, start: str = "2024-01-01") -> Bars:
    """Generate daily bars. Same arguments always give the same bars.

    range: log price is pulled back to its starting level.
    trend: steady upward drift.
    crash: calm first 40%, a steep fall over the next 20%, then weak drift.
    """
    if regime not in REGIMES:
        raise ValueError(f"regime은 {', '.join(REGIMES)} 중 하나여야 합니다")
    if bars < 10:
        raise ValueError("bars는 10 이상이어야 합니다")
    rng = np.random.default_rng(seed)
    shock = rng.normal(0.0, 1.0, bars)
    gap = rng.normal(0.0, 0.0015, bars)
    wick = np.abs(rng.normal(0.0, 0.006, (2, bars)))

    fall_from, fall_to = int(bars * 0.4), int(bars * 0.6)
    fall_drift = np.log(0.55) / max(1, fall_to - fall_from)
    o, c = np.empty(bars), np.empty(bars)
    prev = 0.0  # log(price / 100)
    for i in range(bars):
        o[i] = prev + (gap[i] if i else 0.0)
        if regime == "range":
            step = -0.06 * prev + 0.015 * shock[i]
        elif regime == "trend":
            step = 0.0014 + 0.011 * shock[i]
        elif fall_from <= i < fall_to:
            step = fall_drift + 0.022 * shock[i]
        elif i < fall_from:
            step = -0.06 * prev + 0.015 * shock[i]
        else:
            step = 0.012 * shock[i]
        c[i] = o[i] + step
        prev = c[i]
    hi = np.maximum(o, c) + wick[0]
    lo = np.minimum(o, c) - wick[1]
    ts = _parse_time(start) + np.arange(bars) * np.timedelta64(86_400, "s")
    return Bars(ts, *(100.0 * np.exp(x) for x in (o, hi, lo, c)))


_TIME_NAMES = ("date", "time", "timestamp", "datetime")


def load_csv(path: str) -> Bars:
    """Read date/time, open, high, low, close columns. Extra columns are ignored."""
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.reader(fh)
        header = [h.strip().lower() for h in next(reader, [])]
        time_col = next((header.index(n) for n in _TIME_NAMES if n in header), None)
        missing = [n for n in ("open", "high", "low", "close") if n not in header]
        if time_col is None or missing:
            raise ValueError("CSV 머리글에 date,open,high,low,close 열이 필요합니다")
        cols = [header.index(n) for n in ("open", "high", "low", "close")]
        ts, rows = [], []
        for row in reader:
            if not any(cell.strip() for cell in row):
                continue
            try:
                ts.append(_parse_time(row[time_col]))
                rows.append([float(row[c]) for c in cols])
            except (ValueError, IndexError) as exc:
                raise ValueError(f"CSV {reader.line_num}번째 줄을 읽을 수 없습니다: {exc}") from None
    if not rows:
        raise ValueError("CSV에 데이터 행이 없습니다")
    return Bars(np.array(ts, dtype="datetime64[s]"), *np.array(rows, dtype=float).T)


def _parse_time(text: str) -> np.datetime64:
    """ISO date, ISO datetime (naive means UTC) or unix seconds."""
    text = str(text).strip()
    if text.isdigit() and len(text) == 10:
        return np.datetime64(int(text), "s")
    try:
        if len(text) == 10:
            return np.datetime64(date.fromisoformat(text).isoformat(), "s")
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"날짜 형식이 아닙니다: {text!r}") from None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return np.datetime64(dt.replace(microsecond=0), "s")
