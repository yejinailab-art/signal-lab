"""Webhook receiver for chart-alert style JSON. Orders go to the paper broker only.

Order of checks: size -> authenticity -> shape -> freshness -> replay -> fill.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
from datetime import datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from .broker import DuplicateAlert, Order, PaperBroker

SECRET_ENV = "SIGNAL_LAB_SECRET"
SIGNATURE_HEADER = "X-Signal-Signature"
MAX_BODY = 4096
MAX_AGE = 300  # seconds an alert stays valid
MAX_AHEAD = 60  # tolerated clock skew into the future
MIN_SECRET = 16

_REQUIRED = {"id", "time", "symbol", "side", "qty", "price"}
_ID = re.compile(r"[A-Za-z0-9_.:-]{8,64}")
_SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9._:-]{0,19}")
_NUMBER = re.compile(r"[0-9]{1,9}(\.[0-9]{1,8})?")


class Refused(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def read_secret(env=os.environ) -> bytes:
    secret = env.get(SECRET_ENV, "")
    if len(secret) < MIN_SECRET:
        raise ValueError(f"환경 변수 {SECRET_ENV}에 {MIN_SECRET}자 이상의 비밀값을 넣어 주세요")
    return secret.encode()


def sign(secret: bytes, body: bytes) -> str:
    return "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()


class Receiver:
    """All request logic, independent of HTTP so it can be tested directly."""

    def __init__(self, broker: PaperBroker, secret: bytes, *, auth: str = "hmac",
                 clock: Callable[[], float] = time.time) -> None:
        if auth not in ("hmac", "secret"):
            raise ValueError("auth는 hmac 또는 secret 이어야 합니다")
        self.broker, self.secret, self.auth, self.clock = broker, secret, auth, clock

    def handle(self, body: bytes, signature: str | None) -> tuple[int, dict]:
        try:
            order = self._check(body, signature)
            outcome = self.broker.submit(order, received_at=int(self.clock()))
        except Refused as exc:
            return exc.status, {"ok": False, "code": exc.code, "message": exc.message}
        except DuplicateAlert:
            return 409, {"ok": False, "code": "replay", "message": "이미 처리한 알림입니다"}
        account = self.broker.snapshot()
        if outcome["status"] == "refused":
            return 422, {"ok": False, "code": "refused", "message": outcome["reason"], "account": account}
        return 200, {"ok": True, "simulated": True, "fill": outcome, "account": account}

    def _check(self, body: bytes, signature: str | None) -> Order:
        if len(body) > MAX_BODY:
            raise Refused(413, "too_large", f"본문은 {MAX_BODY}바이트까지입니다")
        if self.auth == "hmac":
            # Verify the raw bytes before parsing anything.
            given = (signature or "").encode("utf-8", "replace")
            if not hmac.compare_digest(given, sign(self.secret, body).encode()):
                raise Refused(401, "bad_signature", "서명이 맞지 않습니다")
            data = _parse(body)
        else:
            data = _parse(body)
            given = data.pop("secret", "")
            if not isinstance(given, str) or not hmac.compare_digest(
                given.encode("utf-8", "replace"), self.secret
            ):
                raise Refused(401, "bad_secret", "비밀값이 맞지 않습니다")
        return self._validate(data)

    def _validate(self, data: dict) -> Order:
        if set(data) != _REQUIRED:
            missing, extra = sorted(_REQUIRED - set(data)), len(set(data) - _REQUIRED)
            detail = f"빠진 항목 {missing}" if missing else f"모르는 항목 {extra}개"
            raise _invalid(detail)
        if not (isinstance(data["id"], str) and _ID.fullmatch(data["id"])):
            raise _invalid("id는 영문·숫자·_.:- 8~64자입니다")
        if not (isinstance(data["symbol"], str) and _SYMBOL.fullmatch(data["symbol"])):
            raise _invalid("symbol은 대문자·숫자 1~20자입니다")
        if data["side"] not in ("buy", "sell"):
            raise _invalid("side는 buy 또는 sell 입니다")
        qty, price = _number(data["qty"], "qty"), _number(data["price"], "price")
        age = self.clock() - _seconds(data["time"])
        if age > MAX_AGE:
            raise Refused(400, "stale", f"{MAX_AGE}초가 지난 알림입니다")
        if age < -MAX_AHEAD:
            raise Refused(400, "future", "알림 시각이 미래입니다")
        return Order(data["id"], data["symbol"], data["side"], qty, price)


def _invalid(message: str) -> Refused:
    return Refused(400, "invalid", message)


def _parse(body: bytes) -> dict:
    def no_duplicates(pairs):
        out = dict(pairs)
        if len(out) != len(pairs):
            raise ValueError("duplicate key")
        return out

    try:
        # Numbers stay as written, so 0.1 never passes through a binary float.
        data = json.loads(body.decode("utf-8"), object_pairs_hook=no_duplicates,
                          parse_float=Decimal, parse_int=Decimal)
    except (ValueError, RecursionError, ArithmeticError):
        raise _invalid("올바른 JSON이 아닙니다") from None
    if not isinstance(data, dict):
        raise _invalid("JSON 객체가 필요합니다")
    return data


def _number(value, name: str) -> Decimal:
    # Alert templates often quote numbers, so plain numeric strings are accepted.
    if isinstance(value, Decimal) and abs(value.adjusted()) < 20:
        value = format(value, "f")  # 1E-8 -> 0.00000001; the guard avoids huge strings
    text = value if isinstance(value, str) else ""
    if not _NUMBER.fullmatch(text) or Decimal(text) <= 0:
        raise _invalid(f"{name}는 0보다 큰 숫자(정수 9자리·소수 8자리까지)입니다")
    return Decimal(text)


def _seconds(value) -> float:
    """Unix seconds, or ISO 8601 with an explicit time zone."""
    if isinstance(value, Decimal) and value == value.to_integral_value() and 0 < value < 10**11:
        return float(value)
    if isinstance(value, str) and len(value) <= 40:
        try:
            when = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if when.tzinfo is not None:
                return when.timestamp()
        except (ValueError, OverflowError):
            pass
    raise _invalid("time은 유닉스 초 또는 시간대가 있는 ISO 8601 입니다")


def make_server(receiver: Receiver, host: str = "127.0.0.1", port: int = 8787,
                log: Callable[[str], None] = print) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        timeout = 10  # a stalled client cannot hold a thread for long
        server_version = "signal-lab"
        sys_version = ""

        def do_GET(self) -> None:
            if self.path == "/health":
                self._reply(200, {"ok": True, "mode": "simulation"})
            else:
                self._reply(404, {"ok": False, "code": "not_found"})

        def do_POST(self) -> None:
            if self.path != "/webhook":
                return self._reply(404, {"ok": False, "code": "not_found"})
            length = self.headers.get("Content-Length", "")
            if not (length.isascii() and length.isdigit()):
                return self._reply(411, {"ok": False, "code": "length_required"})
            if len(length) > 9 or int(length) > MAX_BODY:
                self._reply(413, {"ok": False, "code": "too_large",
                                  "message": f"본문은 {MAX_BODY}바이트까지입니다"})
                # Drop a little unread input so the client can still read the answer.
                self.rfile.read(min(int(length[:9]), 65_536))
                return
            body = self.rfile.read(int(length))
            if len(body) != int(length):
                return self._reply(400, {"ok": False, "code": "invalid"})
            self._reply(*receiver.handle(body, self.headers.get(SIGNATURE_HEADER)))

        def _reply(self, status: int, data: dict) -> None:
            # Status and code only: never the body, the signature or the secret.
            log(f"{self.command} {status} {data.get('code', 'ok')}")
            raw = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args) -> None:
            pass

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server
