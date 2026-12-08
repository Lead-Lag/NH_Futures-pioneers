"""연결 규격 — 실행 엔진 · 시험 서버 · 판정기 · 관제 화면이 함께 쓰는 약속.

이 파일이 바뀌면 두 사람이 같이 확인한다(shared/ 변경 규칙).
값마다 근거를 주석으로 남긴다. 근거 자료: 4주차 모의 실행 7회(11/10~11/13)의 api_calls.csv ·
pair_legs.csv · ws_orders.csv · ticks.csv, 4주차 코드, 공개 저장소 nh-futures-open-api 의
tests/fixtures/nh/O1_K(국내 모의 통보 원본)와 backend/realtime/feeds.py.

반환값의 의미가 핵심이다.
  · place 의 성공(ACCEPTED)은 「주문 접수 확인」까지만. 체결은 통보·주문내역으로 따로 확인한다.
  · cancel 의 성공(CANCEL_ACCEPTED)은 「취소 요청 응답」까지만. 최종 취소·체결 수량은 orders() 로 확정한다.
  · 응답이 없으면 예외 대신 UNKNOWN 을 돌려준다. 재전송 여부는 엔진이 정한다(연결부는 절대 재전송하지 않음).
  · client_id 는 로컬 추적용이다. NH 신규주문에는 이 값으로 중복을 막는 칸이 없으므로,
    시험 서버도 client_id 로 중복 주문을 걸러내면 안 된다(핵심 문제를 가리게 됨).
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Iterable, Protocol

SCHEMA_VERSION = "1"


# ───────────────────────────── 상태값 ─────────────────────────────
class PlaceStatus(str, Enum):
    ACCEPTED = "ACCEPTED"      # 접수 확인 (주문번호 있음)
    REJECTED = "REJECTED"      # 명시적 거절 (거절 코드·메시지 있음)
    UNKNOWN = "UNKNOWN"        # 결과 불명 (응답 없음·연결 끊김). 서버에 주문이 있을 수도, 없을 수도 있음


class CancelStatus(str, Enum):
    CANCEL_ACCEPTED = "CANCEL_ACCEPTED"   # 취소 요청이 받아들여짐 (최종 취소 아님)
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"


class OrderState(str, Enum):
    SENT = "SENT"
    ACCEPTED = "ACCEPTED"
    UNKNOWN = "UNKNOWN"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    CANCEL_PENDING = "CANCEL_PENDING"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"


class TradeState(str, Enum):
    PENDING = "PENDING"
    COMPLETE = "COMPLETE"      # 모든 다리 체결
    ABORTED = "ABORTED"        # 아무것도 체결되지 않고 끝남 (노출 없음)
    UNWOUND = "UNWOUND"        # 일부 체결 → 반대로 되돌려 노출 0 (자동 복구)
    BROKEN = "BROKEN"          # 확인할 수 없거나 되돌리지 못함 → 신규 주문 차단 (안전한 중단)


ENV_NH_DEMO = "nh_demo"
ENV_LOCAL_TEST = "local_test"
ORIGIN_OBSERVED = "observed"
ORIGIN_INJECTED = "injected"


# ───────────────────────────── 자료 형식 ─────────────────────────────
@dataclass(frozen=True)
class Order:
    account: str               # "domestic" | "overseas"
    symbol: str
    side: str                  # "BUY" | "SELL"
    qty: int
    type: str = "MKT"          # "MKT" | "LMT"
    price: float | None = None
    client_id: str = ""        # 엔진이 붙이는 로컬 추적 번호


@dataclass
class Raw:
    """원래 응답·예외 정보. 진단은 이 원본을 보고 한다."""
    http_status: int | None = None
    code: str = ""
    message: str = ""
    body: Any = None
    exception: str = ""


@dataclass
class PlaceResult:
    status: PlaceStatus
    order_id: str = ""
    raw: Raw = field(default_factory=Raw)
    sent_ts: datetime | None = None
    recv_ts: datetime | None = None
    # 응답 대기(2.5초)가 지나 UNKNOWN 으로 판단했어도 요청 자체는 끊지 않는다. 늦게 온 응답을 확인하는 함수:
    # 호출하면 아직 안 왔으면 None, 왔으면 그 응답으로 만든 PlaceResult. 연결부가 지원하지 않으면 None.
    # 근거: other_order 사례에서 붙잡힌 응답이 6초 뒤 주문번호를 담고 돌아왔는데 엔진은 2.5초에 끊어 버렸다.
    late: Any = field(default=None, repr=False, compare=False)


@dataclass
class CancelResult:
    status: CancelStatus
    raw: Raw = field(default_factory=Raw)
    sent_ts: datetime | None = None
    recv_ts: datetime | None = None


@dataclass
class OrderRow:
    """주문내역 한 주문의 요약. 연결부가 체결번호로 중복을 제거해 누적 수량을 만든다
    (국내 주문내역은 체결마다 줄이 따로 오고 exch_exec_no 로 묶음 — 4주차 nh_client.order_fills)."""
    order_id: str
    account: str
    symbol: str
    side: str
    qty: int
    filled: int
    cancelled: int
    avg_price: float
    state: OrderState
    exch_time: datetime | None   # 접수 시각. 국내 occurs1_exch_rcv_tm(HHMMSS) · 해외 occurs1_ord_rcv_tm(YYYYMMDDHHMMSS)
    # 해외 주문내역(12/4 실측)은 칸 이름이 국내와 다르다: 방향 occurs1_trd_tp(국내 trd_div) · 거부 occurs1_rejt_rsn ·
    # 평균가 occurs1_ord_avg_pric · 잔량 occurs1_ord_rem_qty. 주문은 응답 직후 첫 조회에 이미 보였고(확인 상태),
    # 체결은 다음 조회(약 1초 뒤)에 반영됨 → 응답 없는 주문 찾기 규칙(1.5초 첫 조회)을 해외에도 그대로 쓸 수 있음.
    reject_reason: str = ""


@dataclass
class Fill:
    """실시간 체결 통보 한 건. 국내 O1: exec_qty=누적, per_exec_qty=이번(공개 저장소 O1_K 모의 기록).
    해외 O1 (12/4 실측, SFCZ26 2계약 × 2주문, results/overseas_probe_20261204):
      · 주문 하나에 통보 3건: ord_sts 1 접수 → 3 확인 → 6 체결. 국내와 같은 상태 코드
      · exec_qty · per_exec_qty · exec_no 칸이 모두 있음. 접수 통보는 "0000000"처럼 0으로 채운 문자열
      · 시각은 14자리 YYYYMMDDHHMMSS(rcv_tm · exec_tm), 한국 시각, 초 단위 — 국내(HHMMSS 6자리)와 다름
      · 두 주문 모두 한 번에 전량 체결 → exec_qty 가 누적인지 이번 체결분인지는 아직 판별 못 함.
        엔진은 둘 중 큰 값과 체결번호별 합 중 큰 값을 쓰므로(_on_fill) 어느 쪽이든 과대 계산하지 않음."""
    order_id: str
    exec_no: str
    fill_qty: int | None          # 이번 체결량
    cum_qty: int | None           # 누적 체결량
    price: float
    event_ts: datetime | None
    recv_ts: datetime
    state_code: str = ""          # 원래 상태 코드 (국내: 1접수·3확인·4부분·6체결·8자동취소·9거부)
    error_code: str = ""


class Connection(Protocol):
    """계좌 하나(국내 또는 해외)의 연결. 실제 NH 연결과 로컬 시험 연결이 같은 모양이어야 한다.
    연결 대상은 실행을 시작할 때 고정하고 실행 도중 바꾸지 않는다."""
    env: str        # ENV_NH_DEMO | ENV_LOCAL_TEST
    account: str

    def place(self, order: Order, timeout_s: float) -> PlaceResult: ...
    def cancel(self, order: Order, order_id: str, qty: int, timeout_s: float) -> CancelResult: ...
    def orders(self, since: datetime | None = None) -> list[OrderRow]: ...
    def balance(self) -> dict[str, int]: ...          # 종목 → 순포지션(매수 +, 매도 −)
    def subscribe_quotes(self, symbols: Iterable[str], cb: Callable[[str, float, datetime], None]) -> None: ...
    def subscribe_orders(self, cb: Callable[[Fill], None]) -> None: ...


# ───────────────────────────── 규칙 값과 근거 ─────────────────────────────
@dataclass(frozen=True)
class Rules:
    # 근거 파일: week04/results/pair_paper_2026111*/ (모의 실행 7회, 11/10~11/13) — api_calls.csv · pair_legs.csv ·
    # ws_orders.csv · ticks.csv. 12/4 원본에서 다시 계산해 확인함.
    #
    # 주문 응답 대기. 주문 API 응답 최대 615ms(104건), 정상 REST 응답 전체 최대 2,096ms → 0.5초 단위 올림.
    place_timeout_s: float = 2.5
    # UNKNOWN 첫 조회(전송 기준). 전송→접수 통보 최대 854ms(86건) — 이 시각 뒤면 주문이 주문내역에 보인다 → 여유 포함 1.5초.
    # 주의: UNKNOWN 은 응답 대기(2.5초)가 끝나야 생기므로 실제 첫 조회 시각은 전송 후 max(1.5초, 2.5초) = 2.5초.
    # 1.5초 규칙은 응답 대기를 줄이거나 연결이 먼저 끊긴 경우(연결 오류는 즉시 UNKNOWN)에 쓰인다.
    first_query_s: float = 1.5
    # 이후 조회 간격. 4주차 REST 대체 조회 간격. 주문내역 조회 18건 오류 0건, 응답 최대 751ms(그 외 17건 120ms 미만)
    # → 1초 간격이면 앞 조회가 끝난 뒤 다음 조회. 표본이 작아 모의 실행에서 재확인.
    query_interval_s: float = 1.0
    # 해소 한도(전송 기준). 전략마다 exposure_time_limit() 로 계산. 삼성·하이닉스 페어 = 12초.
    resolve_limit_s: float = 12.0
    # 매칭 시간 창 아래쪽 여유. 거래소 접수 시각은 초 단위로 잘려 최대 1초 이르게 보임 + PC·거래소 시계 차
    # 실측 0.45초(ticks.csv 체결 25만 건, 수신 시각 − 거래소 체결 시각 최소 −0.45초) = 1.45초 → 2초.
    # 1초로 두면 경계에서 놓치는 것을 시험으로 확인(test_boundary_second_still_found).
    match_before_s: float = 2.0
    # 체결 대기(접수 후 체결까지). 4주차 leg_timeout 8초를 이어 씀 — 시장가 체결 확인 최대 1,089ms(통보 기준 102건),
    # 주문내역으로 확인한 2건은 최대 2,781ms. 둘 다 8초 안.
    fill_timeout_s: float = 8.0
    # 되돌리기 재시도 횟수. 4주차 청산 재시도 3회(pair_broker retries_exit)를 따름. 4주차 되돌리기는 2회였으나
    # 되돌리기도 청산과 같은 노출 정리라 같은 값으로 맞춤.
    unwind_retries: int = 3
    # 엔진 전용 계좌 운영(자동매매 계좌에서는 사람이 직접 주문하지 않음 — 실행 시작 때 잔고 확인으로 점검).
    # True 면 「응답 없고 주문내역에서도 하나로 못 찾은 다리」를 잔고로 해소한다: 실제 잔고 − 엔진이 아는 포지션의
    # 차이가 그 다리의 방향·수량과 맞을 때만 그만큼 체결된 것으로 보고 평소처럼 되돌린다. 주문을 추측해 고르지 않고,
    # 다른 주문을 취소하지도 않는다. 같은 조건의 미체결 주문이 남아 있으면 신규 주문은 계속 막는다(사람 확인).
    # 주문내역에 후보가 하나도 없으면(유실인지 늦게 보이는지 모름) 다리 전량이 잔고에 반영된 경우만 해소하고 나머지는 멈춘다.
    # False(공용 계좌)면 지금처럼 멈춘다 — 잔고 차이가 엔진 것이라는 근거가 없기 때문.
    dedicated_account: bool = False


def exposure_time_limit(moves_by_horizon: dict[float, list[float]], loss_budget: float,
                        prob: float = 0.01) -> float:
    """한 다리만 들고 있어도 되는 최대 시간(초).

    moves_by_horizon: 보유 시간(초) → 그 시간 동안의 원화 손익 변동 절댓값 표본
                      (|가격 변화| × 승수 × 수량, 체결 기록에서 계산)
    loss_budget:      금액 손절 − 되돌림 비용 (페어: 15만원 − 삼성 실측 1틱 5만원 = 10만원)
    결과: 손실이 loss_budget 이상일 확률이 prob 이상이 되기 직전의 보유 시간.
    페어 실측(11/11~11/13 삼성 10계약, 체결 시점마다 h초 뒤 가격과 비교, 약 10.9만 건):
    12초 0.76% · 13초 1.01% → 12초 (12/4 재계산. 이전 기록 0.85% · 1.05%와 결론 같음).
    """
    ok = 0.0
    for h in sorted(moves_by_horizon):
        xs = moves_by_horizon[h]
        if not xs:
            continue
        share = sum(1 for x in xs if x >= loss_budget) / len(xs)
        if share >= prob:
            break
        ok = h
    return ok if ok > 0 else math.nan


# ───────────────────────────── 기록 형식 (JSONL) ─────────────────────────────
@dataclass
class Event:
    run_id: str
    env: str
    seq: int
    source: str                    # engine | server | nh
    kind: str                      # request | response | fill | state | risk | scenario
    recv_ts: str                   # 우리가 받은(또는 기록한) 시각, 한국시간 ms
    origin: str = ORIGIN_OBSERVED  # observed | injected (injected 는 판정기·보고서만 읽음)
    event_ts: str = ""             # 서버·거래소가 준 사건 시각이 있으면
    account: str = ""
    trade_id: str = ""
    leg: str = ""
    order_id: str = ""
    client_id: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    schema_version: str = SCHEMA_VERSION

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, default=str)
