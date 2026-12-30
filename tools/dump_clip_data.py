"""Dump real run output as JSON for the clip: two grid backtests and two real HTTP posts.

Usage: PYTHONPATH=src python tools/dump_clip_data.py OUT.json
"""

import http.client
import json
import os
import sys
import tempfile
import threading
import time

from signal_lab.broker import PaperBroker
from signal_lab.cli import _parser, compare_regime
from signal_lab.report import to_dict
from signal_lab.webhook import SIGNATURE_HEADER, Receiver, make_server, sign


def grids() -> dict:
    args = _parser().parse_args(["compare"])  # the CLI's own defaults
    out = {"seed": args.seed, "bars": args.bars, "fee": args.fee, "slippage": args.slippage}
    for regime in ("range", "crash"):
        bars, grid, _ = compare_regime(regime, args)
        first = float(bars.close[0])
        step = 2 * args.grid_width * first / args.cells
        out[regime] = to_dict(bars, grid)
        out[regime]["levels"] = [first * (1 - args.grid_width) + step * k for k in range(args.cells + 1)]
        out[regime]["open_cells"] = len(grid.account.lots)
    return out


def webhook() -> dict:
    secret = os.urandom(24).hex().encode()
    with tempfile.TemporaryDirectory() as folder:
        broker = PaperBroker(os.path.join(folder, "paper.db"))
        server = make_server(Receiver(broker, secret), port=0, log=lambda line: None)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        alert = {"id": "alert-0001", "time": int(time.time()), "symbol": "DEMO",
                 "side": "buy", "qty": "2", "price": "100"}
        body = json.dumps(alert).encode()
        replies = []
        for _ in range(2):  # the very same bytes, twice
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            conn.request("POST", "/webhook", body, {SIGNATURE_HEADER: sign(secret, body)})
            res = conn.getresponse()
            replies.append({"status": res.status, "body": json.loads(res.read())})
            conn.close()
        account = broker.snapshot()
        server.shutdown()
        server.server_close()
        broker.close()
    return {"alert": alert, "replies": replies, "account": account}


if __name__ == "__main__":
    with open(sys.argv[1], "w", encoding="utf-8") as fh:
        json.dump({**grids(), "webhook": webhook()}, fh, ensure_ascii=False)
