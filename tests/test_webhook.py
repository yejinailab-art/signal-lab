import http.client
import json
import threading
from decimal import Decimal

import pytest

from signal_lab.broker import PaperBroker
from signal_lab.webhook import MAX_BODY, SIGNATURE_HEADER, Receiver, make_server, read_secret, sign

SECRET = b"unit-test-secret-not-real"
NOW = 1_700_000_000


@pytest.fixture
def broker(tmp_path):
    b = PaperBroker(str(tmp_path / "paper.db"), cash=Decimal(1000), fee=Decimal("0.01"), slippage=Decimal("0.01"))
    yield b
    b.close()


@pytest.fixture
def rx(broker):
    return Receiver(broker, SECRET, clock=lambda: NOW)


def alert(**changes):
    data = {"id": "alert-0001", "time": NOW, "symbol": "DEMO", "side": "buy", "qty": 2, "price": 100}
    data.update(changes)
    return {k: v for k, v in data.items() if v is not None}


def send(rx, data):
    body = data if isinstance(data, bytes) else json.dumps(data).encode()
    return rx.handle(body, sign(SECRET, body))


def untouched(broker):
    s = broker.snapshot()
    return s["cash"] == "1000.00000000" and s["fills"] == 0 and not s["positions"]


def test_fill_and_round_trip_by_hand(rx, broker):
    # Buy 2 @ 100 +1% = 101 -> 202 + fee 2.02 = 204.02
    status, out = send(rx, alert())
    assert status == 200 and out["simulated"] is True
    assert Decimal(out["fill"]["price"]) == 101 and Decimal(out["fill"]["fee"]) == Decimal("2.02")
    assert Decimal(out["account"]["cash"]) == Decimal("795.98")
    # Sell 1 @ 150 -1% = 148.5 -> 148.5 - 1.485 = 147.015; cost was 102.01
    status, out = send(rx, alert(id="alert-0002", side="sell", qty="1", price="150"))
    assert status == 200 and Decimal(out["fill"]["pnl"]) == Decimal("45.005")
    assert Decimal(out["account"]["cash"]) == Decimal("942.995")
    assert Decimal(out["account"]["positions"]["DEMO"]["cost"]) == Decimal("102.01")
    # Selling the rest removes the position.
    _, out = send(rx, alert(id="alert-0003", side="sell", qty="1"))
    assert out["account"]["positions"] == {}


@pytest.mark.parametrize("signature", [None, "", "sha256=", "sha256=" + "0" * 64, "한글", sign(b"other", b"x")])
def test_bad_signature(rx, broker, signature):
    status, out = rx.handle(json.dumps(alert()).encode(), signature)
    assert (status, out["code"]) == (401, "bad_signature") and untouched(broker)


def test_changed_body_breaks_the_signature(rx, broker):
    body = json.dumps(alert()).encode()
    status, _ = rx.handle(body.replace(b'"qty": 2', b'"qty": 9'), sign(SECRET, body))
    assert status == 401 and untouched(broker)


def test_replay_is_refused_and_changes_nothing(rx, broker):
    assert send(rx, alert())[0] == 200
    before = broker.snapshot()
    status, out = send(rx, alert())
    assert (status, out["code"]) == (409, "replay")
    assert send(rx, alert(side="sell", qty=1))[0] == 409  # same id, other content
    assert broker.snapshot() == before


def test_parallel_replays_fill_once(rx, broker):
    codes = []
    threads = [threading.Thread(target=lambda: codes.append(send(rx, alert())[0])) for _ in range(16)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [200] + [409] * 15 and broker.snapshot()["fills"] == 1


@pytest.mark.parametrize("offset,status,code", [
    (-300, 200, None), (-301, 400, "stale"), (60, 200, None), (61, 400, "future")])
def test_time_window(rx, offset, status, code):
    got, out = send(rx, alert(time=NOW + offset))
    assert (got, out.get("code")) == (status, code)


def test_iso_time_needs_a_zone(rx):
    assert send(rx, alert(time="2023-11-15T07:13:20+09:00"))[0] == 200  # equals NOW
    assert send(rx, alert(id="alert-0002", time="2023-11-14T22:13:20Z"))[0] == 200
    assert send(rx, alert(id="alert-0003", time="2023-11-14T22:13:20"))[0] == 400


@pytest.mark.parametrize("change", [
    {"id": None}, {"id": "short"}, {"id": 12345678}, {"id": "a" * 65}, {"symbol": "demo"}, {"symbol": "A;DROP"},
    {"side": "hold"}, {"side": ["buy"]}, {"qty": 0}, {"qty": -1}, {"qty": "1e3"}, {"qty": True}, {"qty": "NaN"},
    {"qty": "0.000000001"}, {"price": 0}, {"price": "9999999999"}, {"price": None}, {"time": "yesterday"},
    {"time": True}, {"extra": 1}, {"qty": float("nan")}, {"qty": 10**30}, {"qty": "２"},
])
def test_invalid_payload(rx, broker, change):
    status, out = send(rx, alert(**change))
    assert (status, out["code"]) == (400, "invalid") and untouched(broker)


@pytest.mark.parametrize("body", [
    b"", b"not json", b"[]", b"\xff\xfe", b"[" * 4000, b'{"id":"aaaaaaaa","id":"bbbbbbbb"}',
    b'{"qty":1e999999999999999999999}', b'{"qty":1e99999999}'])
def test_malformed_body(rx, broker, body):
    assert send(rx, body)[0] == 400 and untouched(broker)


def test_tiny_json_number_is_accepted(rx):
    assert send(rx, alert(qty=0.00000001))[0] == 200


def test_refused_order_uses_up_its_key(rx, broker):
    status, out = send(rx, alert(qty=10))  # 1010 + fee > 1000
    assert (status, out["code"]) == (422, "refused") and untouched(broker)
    assert send(rx, alert(qty=1))[0] == 409
    assert send(rx, alert(id="alert-0002", side="sell", qty=1))[0] == 422  # no shorting


def test_shared_secret_mode(broker):
    rx = Receiver(broker, SECRET, auth="secret", clock=lambda: NOW)
    for wrong in ("nope", None, 5):
        status, out = rx.handle(json.dumps(alert(secret=wrong)).encode(), None)
        assert (status, out["code"]) == (401, "bad_secret")
    assert untouched(broker)
    assert rx.handle(json.dumps(alert(secret=SECRET.decode())).encode(), None)[0] == 200
    stored = "".join(str(row) for row in broker._db.execute("SELECT * FROM alerts"))
    assert SECRET.decode() not in stored


def test_state_survives_a_restart(tmp_path):
    path = str(tmp_path / "keep.db")
    first = PaperBroker(path, cash=Decimal(1000))
    assert send(Receiver(first, SECRET, clock=lambda: NOW), alert())[0] == 200
    saved = first.snapshot()
    first.close()
    again = PaperBroker(path, cash=Decimal(5))  # the new amount must not reset the account
    assert again.snapshot() == saved and saved["fills"] == 1
    assert send(Receiver(again, SECRET, clock=lambda: NOW), alert())[0] == 409  # still remembered
    again.close()


def test_failed_write_rolls_everything_back(rx, broker):
    broker._db.execute("DROP TABLE fills")
    with pytest.raises(Exception):
        send(rx, alert())
    assert broker._db.execute("SELECT cash FROM account").fetchone()[0] == "1000.00000000"
    assert broker._db.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0


def test_secret_must_be_set_and_long_enough():
    for env in ({}, {"SIGNAL_LAB_SECRET": "short"}):
        with pytest.raises(ValueError):
            read_secret(env)
    assert read_secret({"SIGNAL_LAB_SECRET": "x" * 16}) == b"x" * 16


# --- over real HTTP ---------------------------------------------------------


@pytest.fixture
def server(rx):
    lines = []
    srv = make_server(rx, port=0, log=lines.append)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    srv.lines = lines
    yield srv
    srv.shutdown()
    srv.server_close()


def request(server, method="POST", path="/webhook", body=b"", headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        conn.request(method, path, body, headers or {})
        res = conn.getresponse()
        return res.status, json.loads(res.read())
    finally:
        conn.close()


def test_http_fill_replay_and_log(server):
    body = json.dumps(alert()).encode()
    headers = {SIGNATURE_HEADER: sign(SECRET, body)}
    assert request(server, body=body, headers=headers)[0] == 200
    assert request(server, body=body, headers=headers)[0] == 409
    assert request(server, body=body)[0] == 401
    assert server.lines == ["POST 200 ok", "POST 409 replay", "POST 401 bad_signature"]


def test_http_oversized_body(server, broker):
    body = json.dumps(alert(pad="x" * MAX_BODY)).encode()
    assert request(server, body=body, headers={SIGNATURE_HEADER: sign(SECRET, body)})[0] == 413
    # A huge claimed length is refused without waiting for the data.
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    conn.putrequest("POST", "/webhook")
    conn.putheader("Content-Length", "99999999999999")
    conn.endheaders()
    assert conn.getresponse().status == 413
    conn.close()
    assert untouched(broker)


def test_http_other_routes(server):
    assert request(server, "GET", "/health") == (200, {"ok": True, "mode": "simulation"})
    assert request(server, "GET", "/state")[0] == 404
    assert request(server, path="/other")[0] == 404
    assert request(server, headers={"Content-Length": "-1"})[0] == 411
