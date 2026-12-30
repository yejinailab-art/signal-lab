# signal-lab

자동매매 로직이 어떻게 움직이는지 **모의로만** 배우는 작은 파이썬 실험실입니다.

> **학습용 시뮬레이터입니다. 투자 조언이 아닙니다.**
> 거래소 연결, 실제 주문, API 키를 다루는 코드가 없습니다.
> 합성 데이터로 나온 결과는 실제 수익에 대해 아무것도 말해 주지 않습니다.

## 30초 시작

```bash
git clone https://github.com/yejinailab-art/signal-lab.git && cd signal-lab
python -m venv .venv && . .venv/bin/activate
pip install -e .
signal-lab compare
```

같은 그리드 봇을 세 가지 합성 시장에 넣은 실제 출력입니다 (기본 시드 42).

```text
항목                            횡보  상승 추세     급락
--------------------------------------------------------
표시 수익률 (닫힌 그리드만)   +8.57%     +6.93%   +2.48%
열린 재고 평가손익            -0.11%      0.00%  -42.43%
실제 총손익 (둘의 합)         +8.46%     +6.93%  -39.95%
최대 낙폭(MDD)                -7.30%     -1.91%  -48.82%
닫힌 그리드 / 열린 칸         16 / 5      7 / 0   5 / 10
승률(닫힌 그리드)            100.00%    100.00%  100.00%
단순 보유                     +0.39%    +52.10%  -46.80%
```

읽는 법:

- **급락**: 닫힌 칸만 세면 +2.48%, 승률 100%입니다. 못 판 10칸까지 세면 −39.95%입니다.
- **상승 추세**: 봇은 칸을 다 팔고 현금으로 남아, 단순 보유의 상승을 대부분 놓칩니다.
- **횡보**: 이 시세는 평균으로 되돌아오게 만든 것이라 그리드가 잘되는 것이 당연합니다. 실력의 증거가 아닙니다.

시드 하나는 우연일 수 있습니다. `signal-lab compare --seeds 200`은 시드 200개의 중앙값도 보여 줍니다.
시드 42~241에서 급락장 중앙값은 표시 +4.19%, 실제 −35.78%였고, 98%에서 표시는 플러스인데 실제는 마이너스였습니다.
기본 시드 42는 몇 개를 돌려 본 뒤 중앙값에 가까운 것으로 골랐습니다.

## 기능

| 명령 | 하는 일 |
|---|---|
| `signal-lab backtest ma\|grid\|dca` | 전략 하나를 돌리고 **단순 보유와 나란히** 표시. `--start`로 시작일 선택 |
| `signal-lab compare` | 같은 그리드 봇의 표시 수익률과 실제 총손익을 횡보·추세·급락에서 비교 |
| `signal-lab serve` | 차트 알림 형식의 JSON을 받아 모의 계좌(SQLite)에 체결 |
| `signal-lab send-test` | 내 컴퓨터의 수신 서버에 정상·재전송·위조·만료·과대 알림을 보내 보기 |

```bash
signal-lab backtest ma --csv examples/sample.csv --start 2024-02-01
signal-lab backtest grid --regime crash --start 2024-03-01
signal-lab backtest dca --regime trend --every 10 --share 0.05 --take-profit 0.1
signal-lab compare --json result.json
```

차트 그림은 `pip install -e ".[plot]"` 뒤 `backtest`에 `--plot chart.png`를 붙이면 됩니다.
CSV에는 `date,open,high,low,close` 열이 필요합니다. 순서가 어긋나거나 값이 이상하면 고치지 않고 거절합니다.

### 웹훅 실험

터미널 두 개에 같은 비밀값(16자 이상)을 넣습니다.

```bash
export SIGNAL_LAB_SECRET="여기에-직접-만든-긴-비밀값"
signal-lab serve                              # 터미널 1
signal-lab send-test                          # 터미널 2 → 200
signal-lab send-test --scenario replay        # 200 다음 409
signal-lab send-test --scenario bad-signature # 401
signal-lab send-test --scenario stale         # 400
signal-lab send-test --scenario oversized     # 413
```

알림 본문입니다. 여섯 항목이 모두 있어야 하고, 모르는 항목이 있으면 거절합니다.

```json
{"id": "alert-0001", "time": "2024-01-01T09:00:00+09:00", "symbol": "DEMO", "side": "buy", "qty": "1", "price": "100"}
```

- `--auth hmac`(기본): `X-Signal-Signature: sha256=<본문 원문의 HMAC-SHA256 16진수>` 헤더
- `--auth secret`: 헤더를 못 붙이는 알림 도구용. 본문에 `"secret"` 항목을 넣습니다. 비밀값이 본문에 그대로 실리므로 HMAC보다 약합니다.

## 어떻게 동작하나

**미래를 보지 않기.** 전략은 i번째 봉까지의 종가만 받고, 주문은 항상 i+1번째 봉의 **시가**에 체결됩니다.
뒤의 봉을 전략에 넘기지 않으며, 미래 봉을 바꿔도 과거 체결이 그대로인지 테스트합니다.

**비용.** 매수가는 시가 × (1 + 슬리피지), 매도가는 시가 × (1 − 슬리피지)이고 수수료는 양쪽에 붙습니다.
기본값은 수수료 0.1%, 슬리피지 0.05%입니다. 단순 보유에도 같은 비용이 듭니다.

**전략.**

- 이동평균 교차: 빠른 평균이 느린 평균보다 위면 보유, 아니면 현금. 시작일 이전 봉은 평균 계산에만 씁니다.
- 그리드: 범위를 같은 간격으로 나눠, 종가가 칸 아래선 이하면 사고 위선 이상이면 팝니다. 아래로 빠지면 계속 들고 있습니다.
- DCA: 일정 간격으로 초기 자금의 일정 비율을 삽니다. 원하면 평균 단가 대비 익절을 켤 수 있습니다.

**손익 등식.** `실제 총손익 = 닫힌 거래 손익 + 열린 재고 평가손익`. 이 식과 현금+재고 보존을 60개 합성 시장에서 테스트합니다.

**웹훅 검사 순서.** 크기(4096바이트) → 서명 → 형식 → 시각(300초 이내) → 중복 → 모의 체결.
중복 확인과 체결은 한 트랜잭션이라, 같은 알림 16개가 동시에 와도 한 번만 체결됩니다.
잔액 부족 등으로 거절된 알림의 id도 소모됩니다. 비밀값은 환경 변수로만 받고 로그나 DB에 남기지 않습니다.

## 테스트

```bash
pip install -e ".[test]"
pytest -q
```

직접 돌린 결과입니다: `171 passed` (Python 3.10, 3.11, 3.12, 3.13 각각, Linux).
체결가·수수료·낙폭·승률·그리드는 손으로 계산한 값과 비교합니다.

## 한계

- 모든 주문이 다음 시가에 체결됩니다. 실제 그리드 봇은 보통 지정가 주문을 미리 걸어 두므로 체결가가 다릅니다.
- 호가 깊이, 부분 체결, 거래 정지, 세금, 이자, 공매도, 레버리지는 없습니다.
- 종목 하나, 매수 방향만 다룹니다.
- 합성 시세는 단순한 난수 모델입니다. 실제 시장의 변동성 군집이나 갭을 흉내 내지 않습니다.
- 모의 브로커는 알림에 적힌 가격을 그대로 믿고 비용만 더합니다. 시세를 확인하지 않습니다.
- 수신 서버는 TLS도 요청 횟수 제한도 없는 학습용입니다. 기본은 내 컴퓨터에서만 열립니다. 인터넷에 직접 열지 마세요.

## Third-party

| 패키지 | 쓰임 | 라이선스 |
|---|---|---|
| numpy | 실행 | BSD-3-Clause |
| matplotlib | `--plot`에만 (선택) | matplotlib license (BSD 계열) |
| pytest | 테스트 | MIT |
| setuptools | 빌드 | MIT |
| @napi-rs/canvas | 데모 영상 그리기 (`tools/`, 선택) | MIT |
| pretendard | 데모 영상 글꼴 (`tools/`, 선택) | OFL-1.1 |

데모 영상은 `cd tools && npm install && node capture.mjs`로 다시 만들 수 있습니다 (ffmpeg 필요).
영상 속 숫자는 그때 실제로 돌린 백테스트와 HTTP 응답에서 옵니다.

## 라이선스

MIT

---

## English

A small Python lab for learning how automated-trading logic behaves, **in simulation only**.
It is not investment advice. There is no exchange connection, no real order code and no API-key handling,
and results on synthetic data say nothing about real returns.

- `signal-lab backtest ma|grid|dca` runs one strategy beside buy-and-hold, with fees and slippage. Signals see closes up to bar i and fill at the open of bar i+1.
- `signal-lab compare` runs the same grid bot in range, trend and crash regimes and separates the "displayed" profit (closed cells only) from the true total P&L that includes open inventory. With the default seed the crash case shows +2.48% displayed and −39.95% true.
- `signal-lab serve` receives chart-alert style JSON, checks size, HMAC signature (or a shared secret), payload, age and replay, then fills a paper account in SQLite.
- `signal-lab send-test` sends good and bad alerts to that server on your own computer.

Install with `pip install -e .` (Python 3.10+, numpy). Tests: `pip install -e ".[test]" && pytest -q`; 171 passed on Python 3.10 to 3.13 on Linux.
Licence: MIT.
