"""Command line: signal-lab backtest | compare | serve | send-test."""

from __future__ import annotations

import argparse
import http.client
import json
import sys
import time
import uuid
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import numpy as np

from . import __version__, report
from .broker import PaperBroker
from .data import REGIMES, Bars, load_csv, synthetic
from .engine import Costs, run
from .strategies import DCA, BuyAndHold, Grid, MovingAverageCross
from .webhook import MAX_AGE, MAX_BODY, SIGNATURE_HEADER, Receiver, make_server, read_secret, sign

REGIME_KO = {"range": "횡보", "trend": "상승 추세", "crash": "급락"}


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return args.func(args) or 0
    except (ValueError, OSError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 2


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="signal-lab", description="자동매매 로직 모의 실험실. " + report.DISCLAIMER)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--bars", type=int, default=360, help="합성 봉 개수 (기본 360)")
    common.add_argument("--seed", type=int, default=42, help="합성 데이터 시드 (기본 42)")
    common.add_argument("--cash", type=float, default=10_000, help="모의 초기 자금 (기본 10000)")
    common.add_argument("--fee", type=float, default=0.001, help="편도 수수료 비율 (기본 0.001)")
    common.add_argument("--slippage", type=float, default=0.0005, help="슬리피지 비율 (기본 0.0005)")
    common.add_argument("--cells", type=int, default=10, help="그리드 칸 수 (기본 10)")
    common.add_argument("--grid-width", type=float, default=0.2, help="첫 종가 기준 그리드 폭 (기본 0.2 = ±20%%)")
    common.add_argument("--json", metavar="FILE", help="실행 결과를 JSON으로 저장")

    b = sub.add_parser("backtest", parents=[common], help="전략 하나를 돌리고 단순 보유와 나란히 표시")
    b.add_argument("strategy", choices=("ma", "grid", "dca"))
    source = b.add_mutually_exclusive_group()
    source.add_argument("--regime", choices=REGIMES, default="range", help="합성 시세 종류")
    source.add_argument("--csv", metavar="FILE", help="date,open,high,low,close CSV")
    b.add_argument("--start", help="시작일 (예: 2024-06-01)")
    b.add_argument("--fast", type=int, default=10)
    b.add_argument("--slow", type=int, default=30)
    b.add_argument("--grid-lower", type=float, help="그리드 하단 가격")
    b.add_argument("--grid-upper", type=float, help="그리드 상단 가격")
    b.add_argument("--every", type=int, default=10, help="DCA 매수 간격(봉)")
    b.add_argument("--share", type=float, default=0.05, help="DCA 1회 매수 = 초기 자금의 비율")
    b.add_argument("--take-profit", type=float, help="DCA 익절 기준 (예: 0.1)")
    b.add_argument("--plot", metavar="PNG", help="차트 저장 (matplotlib 필요)")
    b.set_defaults(func=_backtest)

    c = sub.add_parser("compare", parents=[common], help="같은 그리드 봇을 횡보·추세·급락에서 비교")
    c.add_argument("--seeds", type=int, default=1, metavar="N", help="시드 N개를 돌려 중앙값도 표시")
    c.set_defaults(func=_compare)

    s = sub.add_parser("serve", help="웹훅 수신 서버 (모의 체결만)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8787)
    s.add_argument("--db", default="paper.db", help="모의 계좌 SQLite 파일")
    s.add_argument("--auth", choices=("hmac", "secret"), default="hmac",
                   help="hmac: 서명 헤더 / secret: 본문의 secret 항목")
    s.add_argument("--cash", type=_decimal, default=Decimal(10_000), help="새 계좌의 모의 자금")
    s.add_argument("--fee", type=_decimal, default=Decimal("0.001"))
    s.add_argument("--slippage", type=_decimal, default=Decimal("0.0005"))
    s.set_defaults(func=_serve)

    t = sub.add_parser("send-test", help="내 컴퓨터의 수신 서버에 시험 알림 전송")
    t.add_argument("--url", default="http://127.0.0.1:8787/webhook")
    t.add_argument("--auth", choices=("hmac", "secret"), default="hmac")
    t.add_argument("--symbol", default="DEMO")
    t.add_argument("--side", choices=("buy", "sell"), default="buy")
    t.add_argument("--qty", default="1")
    t.add_argument("--price", default="100")
    t.add_argument("--scenario", choices=("ok", "replay", "bad-signature", "stale", "oversized"), default="ok",
                   help="정상 전송 또는 거절되어야 하는 상황")
    t.set_defaults(func=_send_test)
    return p


def _decimal(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise argparse.ArgumentTypeError("숫자가 아닙니다") from None
    if not value.is_finite():
        raise argparse.ArgumentTypeError("유한한 숫자가 필요합니다")
    return value


def _strategy(args):
    if args.strategy == "ma":
        return MovingAverageCross(args.fast, args.slow)
    if args.strategy == "dca":
        return DCA(args.every, args.share, args.take_profit)
    return Grid(args.cells, args.grid_width, args.grid_lower, args.grid_upper)


def _backtest(args) -> None:
    bars = load_csv(args.csv) if args.csv else synthetic(args.regime, bars=args.bars, seed=args.seed)
    strategy = _strategy(args)
    options = {"start": args.start, "cash": args.cash, "costs": Costs(args.fee, args.slippage)}
    result = run(bars, strategy, **options)
    hold = run(bars, BuyAndHold(), **options)
    source = args.csv or f"합성 {REGIME_KO[args.regime]} 시세 (시드 {args.seed})"
    day = lambda i: str(bars.ts[i])[:10]  # noqa: E731
    print(f"{strategy.name} · {source} · {day(result.first_bar)} ~ {day(-1)}\n")
    print(report.result_table([(strategy.name, result), (BuyAndHold.name, hold)]))
    if result.unfilled:
        print(f"\n마지막 봉에서 나온 주문 {result.unfilled}건은 다음 봉이 없어 체결되지 않았습니다.")
    print("\n" + report.DISCLAIMER)
    if args.json:
        _write_json(args.json, {"strategy": report.to_dict(bars, result), "hold": report.to_dict(bars, hold)})
    if args.plot:
        report.plot(args.plot, bars, result, hold)


def compare_regime(regime: str, args) -> tuple[Bars, object, object]:
    bars = synthetic(regime, bars=args.bars, seed=args.seed)
    options = {"cash": args.cash, "costs": Costs(args.fee, args.slippage)}
    return bars, run(bars, Grid(args.cells, args.grid_width), **options), run(bars, BuyAndHold(), **options)


def _compare(args) -> None:
    if args.seeds < 1:
        raise ValueError("--seeds는 1 이상이어야 합니다")
    runs = {regime: compare_regime(regime, args) for regime in REGIMES}
    print(f"같은 그리드 봇 ({args.cells}칸, ±{args.grid_width:.0%}), 다른 시장 · 합성 데이터 시드 {args.seed}\n")
    rows = [["항목"] + [REGIME_KO[r] for r in REGIMES]]
    for label, get in (
        ("표시 수익률 (닫힌 그리드만)", lambda g, h: report.pct(g.displayed_return)),
        ("열린 재고 평가손익", lambda g, h: report.pct(g.open_pnl / g.initial_cash)),
        ("실제 총손익 (둘의 합)", lambda g, h: report.pct(g.total_return)),
        ("최대 낙폭(MDD)", lambda g, h: report.pct(-g.max_drawdown)),
        ("닫힌 그리드 / 열린 칸", lambda g, h: f"{len(g.closed)} / {len(g.account.lots)}"),
        ("승률(닫힌 그리드)", lambda g, h: report.pct(g.win_rate, signed=False)),
        ("단순 보유", lambda g, h: report.pct(h.total_return)),
    ):
        rows.append([label] + [get(*runs[r][1:]) for r in REGIMES])
    print(report.table(rows))
    print("\n표시 수익률은 팔린 칸의 이익만 셉니다. 아직 못 판 칸의 손실은 '실제 총손익'에만 나타납니다.")
    print("횡보 시세는 평균으로 되돌아오게 만든 것이라 그리드에 유리한 것이 당연합니다.")

    if args.seeds > 1:
        rows = [[f"시드 {args.seed}~{args.seed + args.seeds - 1} 중앙값"] + [REGIME_KO[r] for r in REGIMES]]
        columns = []
        for regime in REGIMES:
            many = []
            for seed in range(args.seed, args.seed + args.seeds):
                _, g, h = compare_regime(regime, argparse.Namespace(**{**vars(args), "seed": seed}))
                many.append((g.displayed_return, g.total_return, h.total_return))
            shown, total, hold = np.array(many).T
            columns.append([report.pct(np.median(shown)), report.pct(np.median(total)),
                            report.pct(np.median(hold)), f"{np.mean((shown > 0) & (total < 0)):.0%}"])
        labels = ("표시 수익률", "실제 총손익", "단순 보유", "표시는 +, 실제는 - 인 비율")
        rows += [[label] + [col[i] for col in columns] for i, label in enumerate(labels)]
        print("\n" + report.table(rows))
    print("\n" + report.DISCLAIMER)
    if args.json:
        _write_json(args.json, {r: {"grid": report.to_dict(b, g), "hold": report.to_dict(b, h)}
                                for r, (b, g, h) in runs.items()})


def _write_json(path: str, data: dict) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)


def _serve(args) -> None:
    secret = read_secret()
    broker = PaperBroker(args.db, cash=args.cash, fee=args.fee, slippage=args.slippage)
    try:
        server = make_server(Receiver(broker, secret, auth=args.auth), args.host, args.port,
                             log=lambda line: print(time.strftime("%H:%M:%S"), line, flush=True))
        account = broker.snapshot()
        print(f"모의 웹훅 수신: http://{args.host}:{server.server_port}/webhook (인증 {args.auth})")
        print(f"모의 현금 {account['cash']} · 체결 {account['fills']}건 · 실제 주문 기능 없음 · 종료 Ctrl+C", flush=True)
        if args.host not in ("127.0.0.1", "localhost", "::1"):
            print("주의: 이 서버는 암호화(TLS)를 하지 않습니다. 외부에 직접 열지 마세요.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\n종료했습니다.")
        finally:
            server.server_close()
    finally:
        broker.close()


def _send_test(args) -> int:
    url = urlsplit(args.url)
    # Loopback only, so this can never deliver an alert to some real service.
    if url.scheme != "http" or url.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("send-test는 내 컴퓨터(localhost)로만 보냅니다")
    secret = read_secret()
    alert = {"id": uuid.uuid4().hex, "time": int(time.time()), "symbol": args.symbol,
             "side": args.side, "qty": args.qty, "price": args.price}
    if args.scenario == "stale":
        alert["time"] -= MAX_AGE + 60
    if args.scenario == "oversized":
        alert["pad"] = "x" * MAX_BODY
    if args.auth == "secret":
        alert["secret"] = "wrong" if args.scenario == "bad-signature" else secret.decode()
    body = json.dumps(alert).encode()
    headers = {"Content-Type": "application/json"}
    if args.auth == "hmac":
        headers[SIGNATURE_HEADER] = sign(b"wrong" if args.scenario == "bad-signature" else secret, body)

    status = 0
    for _ in range(2 if args.scenario == "replay" else 1):
        conn = http.client.HTTPConnection(url.hostname, url.port or 80, timeout=10)
        try:
            conn.request("POST", url.path or "/webhook", body, headers)
            response = conn.getresponse()
            status = response.status
            print(status, response.read().decode())
        finally:
            conn.close()
    expected = {"ok": 200, "replay": 409, "bad-signature": 401, "stale": 400, "oversized": 413}
    return 0 if status == expected[args.scenario] else 1
