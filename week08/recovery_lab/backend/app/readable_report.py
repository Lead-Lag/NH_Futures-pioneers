"""저장된 판정·증거를 변경하지 않고 사람이 읽는 HTML만 만든다.

중요한 경계:
* PASS/FAIL을 다시 계산하지 않는다. 서버가 저장한 verdict를 그대로 표시한다.
* 진입량 설명에는 plan_exercised의 근거 사건만 쓴다. 현재 원장이나 마감 뒤
  체결로 부족한 진입을 보충하면 과거 판정을 잘못 설명하게 된다.
* 사건 시각은 서버 기록(at)을 KST로 표시한다. 시험으로 변형한 표시 접수
  시각(display_created_at)은 사건 정렬에 사용하지 않는다.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import html
import json
from typing import Any

from .report_guidance import build_next_checks, reconciliation_summary, select_reconciliation_events

KST = timezone(timedelta(hours=9))
SIDES = {"BUY": "매수", "SELL": "매도"}
STATES = {"FILLED": "전량 체결", "ACCEPTED": "접수", "PENDING_ACCEPTANCE": "접수 대기",
          "PARTIAL": "부분 체결", "PARTIALLY_FILLED": "부분 체결", "CANCELLED": "취소 완료",
          "CANCELED": "취소 완료", "REJECTED": "거절"}
VERDICTS = {"PASS": "조건 충족", "FAIL": "조건 미충족", "NOT_EXERCISED": "필수 경로 미실행",
            "INCONCLUSIVE": "관찰 중·판단 보류", "PENDING": "확인 대기", "ERROR": "도구 오류",
            "UNSUPPORTED": "지원 범위 밖"}
POSITIONS = {"restored_initial": "초기 보유로 복원", "initial_unchanged": "초기 보유 유지 · 복구 완료와 구별",
             "holding_declared": "선언한 포지션 보유", "no_order_committed": "주문 미접수",
             "unresolved_exposure": "잔여 노출 미해결", "pending": "판정 범위의 경로 확인 대기"}
CASE_NAMES = {"normal_round_trip": "정상 왕복", "normal_hold": "정상 진입 후 보유",
              "accepted_response_lost": "접수 후 응답 유실", "cancel_fill_race": "취소 직전 체결 경합",
              "second_leg_rejected_restore": "지정 다리 거절 후 복원", "history_visibility_delayed": "주문내역 표시 지연",
              "timestamp_boundary": "접수 시각 경계·정밀도", "ambiguous_order_candidates": "비슷한 외부 주문 후보",
              "acceptance_delayed": "실제 접수 지연", "request_lost_before_acceptance": "접수 전 요청 유실"}


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _json(value: Any) -> str:
    return _esc(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _num(value: Any) -> str:
    if value is None:
        return "미기록"
    try:
        number = Decimal(str(value))
        if number.is_finite():
            return format(number, ",f")
    except (InvalidOperation, ValueError):
        pass
    return str(value)


def _time(value: Any, *, full: bool = False) -> str:
    """시간대 없는 자료에는 임의로 KST를 부여하지 않는다."""
    if not value:
        return "미기록"
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if moment.tzinfo is None:
            return str(value) + " (시간대 미기록)"
        moment = moment.astimezone(KST)
        return moment.strftime("%Y-%m-%d %H:%M:%S.%f" if full else "%H:%M:%S.%f")[:-3]
    except (ValueError, TypeError, OverflowError):
        return str(value)


def _account(value: dict) -> str:
    return str(value.get("account_id") or "default")


def _http_error(event: dict) -> bool:
    """구형 기록의 문자열 상태 코드도 읽고 미기록 상태를 오류로 추측하지 않는다."""
    if event.get("kind") != "http.response.attempt":
        return False
    try:
        return 400 <= int(_dict(event.get("data")).get("status_code")) <= 599
    except (TypeError, ValueError, OverflowError):
        return False


def _key(value: dict) -> str:
    account, symbol = _account(value), str(value.get("symbol", ""))
    return symbol if account == "default" else f"{account}::{symbol}"


def _name(spec: dict, value: dict) -> str:
    symbol, account = str(value.get("symbol", "")), _account(value)
    item = next((item for item in _list(spec.get("instruments"))
                 if isinstance(item, dict) and str(item.get("symbol", "")) == symbol and _account(item) == account), {})
    return str(item.get("name") or symbol or "종목 미기록")


def _side(value: Any) -> str:
    return SIDES.get(str(value), str(value or "방향 미기록"))


def _details(title: str, value: Any, *, extra: str = "") -> str:
    return f'<details class="raw"><summary>{_esc(title)}</summary>{extra}<pre>{_json(value)}</pre></details>'


def _badge(value: Any) -> str:
    verdict = str(value or "미기록")
    tone = "ok" if verdict == "PASS" else "bad" if verdict in {"FAIL", "ERROR", "UNSUPPORTED"} else "wait"
    return f'<span class="badge {tone}">{_esc(verdict)} · {_esc(VERDICTS.get(verdict, verdict))}</span>'


def _event_refs(check: dict, index: dict[str, str]) -> str:
    ids = _list(check.get("evidence_ids", check.get("evidence")))
    if not ids:
        return '<span class="muted">연결된 사건 없음</span>'
    return " ".join(f'<a class="event-link" href="#{_esc(index[str(value)])}" title="{_esc(value)}">사건 #{_esc(str(value).rsplit(":", 1)[-1])}</a>'
                    if str(value) in index else f'<span class="muted">{_esc(value)} · 원문 미포함</span>' for value in ids)


def _plan(spec: dict, checks: list, events: list, run_id: Any) -> tuple[list[dict], str, bool]:
    """판정 근거를 설명하는 수량표. 반환값으로 원래 판정을 교체하지 않는다."""
    check = next((item for item in checks if item.get("id") == "plan_exercised"), {})
    case = spec.get("case_id")
    rejected = spec.get("reject_intent_index", 1)
    rows = []
    for number, intent in enumerate(_list(spec.get("intents"))):
        if not isinstance(intent, dict):
            continue
        role = "entry"
        if case == "request_lost_before_acceptance":
            role = "request_loss"
        elif case == "second_leg_rejected_restore":
            role = "rejected" if number == rejected else "later" if number > rejected else "entry"
        rows.append({"intent": intent, "role": role, "required": intent.get("quantity") if role == "entry" else None, "filled": 0})
    ids = check.get("evidence_ids", check.get("evidence"))
    if not isinstance(ids, list):
        return rows, "이전 기록에 진입 판정의 근거 목록이 없습니다. 현재 원장으로 판정 당시 체결량을 추측하지 않습니다.", False
    lookup = {}
    for event in events:
        if not isinstance(event, dict) or event.get("run_id", run_id) != run_id:
            continue
        lookup[str(event.get("id", event.get("event_id", event.get("seq"))))] = event
        lookup[str(event.get("seq"))] = event
    chosen = [lookup.get(str(value)) for value in dict.fromkeys(map(str, ids))]
    if any(event is None for event in chosen):
        return rows, "일부 판정 근거 사건이 이 보고서에 없어 종목별 체결량을 확인할 수 없습니다.", False
    seen_events, seen_execs = set(), set()
    for event in chosen:
        event_identity = str(event.get("id", event.get("seq")))
        if event_identity in seen_events:
            continue
        seen_events.add(event_identity)
        if event.get("kind") != "order.filled":
            continue
        data = _dict(event.get("data"))
        order, execution = _dict(data.get("order")), _dict(data.get("execution"))
        if order.get("owner", "target") != "target":
            continue
        quantity = execution.get("quantity")
        if isinstance(quantity, bool) or not isinstance(quantity, (int, float)) or quantity <= 0:
            return rows, "근거의 개별 체결 수량이 누락되어 수량을 확정하지 않습니다.", False
        execution_id = (_account(order), str(execution.get("id") or event_identity))
        if execution_id in seen_execs:
            continue
        seen_execs.add(execution_id)
        for row in rows:
            intent = row["intent"]
            if _key(intent) == _key(order) and intent.get("side") == order.get("side"):
                row["filled"] += quantity
    verdict = check.get("verdict", check.get("status"))
    if verdict == "NOT_EXERCISED":
        message = "시작 제한 안에 필수 경로가 실행되지 않았습니다. 아래 수량은 서버 판정의 근거 범위만 나타내며, 뒤늦은 주문이 전혀 없었다는 뜻은 아닙니다."
    elif case == "request_lost_before_acceptance":
        message = "접수 전 요청 유실 사례는 전량 진입 체결을 요구하지 않습니다. 주문 미접수와 후속 행동을 서버 검사 결과로 확인합니다."
    elif case == "second_leg_rejected_restore":
        message = "거절 대상 이전 다리의 전량 체결과 지정 다리 거절을 확인하는 사례입니다. 거절 대상·후속 다리를 체결 누락으로 부르지 않습니다."
    else:
        short = [row for row in rows if row["required"] is not None and row["filled"] < row["required"]]
        if short:
            names = " · ".join(f'{_name(spec, row["intent"])} {_side(row["intent"].get("side"))} {_num(row["filled"])}/{_num(row["required"])}' for row in short)
            message = f'{names} — ' + ("선언한 진입 수량에 미달했습니다." if verdict == "FAIL" else "판정 범위에서 필요한 체결을 아직 확인하지 못했습니다.")
        else:
            message = "선언 방향의 진입 체결 수량을 확인했습니다. 순서·거절 등 나머지 조건은 저장된 서버 검사 결과를 따릅니다."
    return rows, message, True


def _event_sentence(event: dict, spec: dict) -> tuple[str, str]:
    # 조회의 실제 반환 필드를 읽되 클라이언트의 수신·내부 판단으로 해석하지 않는다.
    query_summary = reconciliation_summary(event, spec)
    if query_summary is not None:
        return query_summary, ""
    data, kind = _dict(event.get("data")), str(event.get("kind", ""))
    order = _dict(data.get("order"))
    who = f'{_name(spec, order)} {_side(order.get("side"))}' if order else "주문"
    qty = _num(order.get("quantity"))
    if kind == "order.accepted":
        sentence = f"{who} {qty}계약 주문을 접수했습니다."
    elif kind == "order.pending":
        sentence = f"{who} {qty}계약에 번호를 발급했으며 실제 접수 확정을 기다립니다."
    elif kind == "order.filled":
        execution = _dict(data.get("execution"))
        sentence = f'{who} {_num(execution.get("quantity"))}계약이 {_num(execution.get("price"))}에 체결됐습니다.'
    elif kind == "order.cancelled":
        sentence = f'{who} 주문의 취소를 처리했습니다. 체결·취소 수량은 원장을 함께 확인하세요.'
    elif kind == "order.injected":
        sentence = f'{who} {qty}계약의 외부 후보 주문을 시험 조건으로 추가했습니다.'
    elif kind in {"order.rejected", "cancel.rejected"}:
        sentence = f'주문 또는 취소 요청을 거절했습니다. 코드: {data.get("code", "미기록")}. {data.get("message", "")}'
    elif kind == "request.not_committed":
        sentence = "요청을 관측했지만 주문 원장에 접수하기 전에 합성 전송 실패를 적용했습니다."
    elif kind == "fault.triggered":
        sentence = "선택한 장애 조건을 실제로 발동했습니다."
    elif kind == "violation":
        sentence = f'검사 위반을 기록했습니다. {data.get("message", data.get("code", "세부 내용은 원문 확인"))}'
    elif kind == "http.request":
        endpoint = str(data.get("path", "")).rsplit("/", 1)[-1]
        label = {"order-history": "주문내역 조회", "open-interest": "잔고 조회", "order": "주문", "cancel": "취소", "price": "현재가 조회", "chart-minute": "분봉 조회", "token": "토큰 발급"}.get(endpoint, endpoint)
        sentence = f'{label} 요청을 받았습니다. {data.get("method", "")} {data.get("path", "")}'
    elif kind == "http.response.attempt":
        sentence = f'HTTP {data.get("status_code", "미기록")} 응답 전송을 시도했습니다. 대상 프로그램의 수신·이해 성공은 미확인입니다.'
    elif kind == "http.response.delayed":
        sentence = f'선택한 응답 전달을 {_num(data.get("delay_seconds"))}초 늦추도록 설정했습니다.'
    elif kind == "ws.order.delayed":
        sentence = f'주문 {data.get("order_id", "")}의 실시간 통보 전달을 {_num(data.get("delay_seconds"))}초 늦춥니다.'
    elif kind == "ws.send":
        sentence = "WebSocket 메시지 전송을 시도했습니다. 대상 프로그램의 수신·활용은 미확인입니다."
    elif kind == "ws.received":
        sentence = "대상 프로그램의 WebSocket 메시지를 받았습니다."
    elif kind == "ws.subscribed":
        sentence = "실시간 구독 요청을 받았습니다."
    elif kind == "ws.connected":
        sentence = "로컬 WebSocket 연결을 관측했습니다."
    elif kind == "ws.closed":
        sentence = "로컬 WebSocket 연결 종료를 관측했습니다. 사용자 프로세스 종료의 증명은 아닙니다."
    elif kind == "ws.session.initialized":
        sentence = "시험 계좌의 WebSocket 세션을 초기화했습니다."
    elif kind == "issue.reported":
        code = str(data.get("code", ""))
        sentence = "과거 봉을 제공하지 않아 빈 차트 응답을 반환했습니다." if code == "I_SIM_NO_HISTORY" else f'{data.get("severity", "안내")} 기록: {code}. {data.get("message", "")}'
    else:
        sentence = {"run.prepared": "시험 입력과 적용 규칙을 준비했습니다.", "run.armed": "연결 준비를 마쳤습니다. 대상 프로그램의 실행을 기다립니다.", "target.first_request": "대상 프로그램의 첫 통신을 관측했습니다.", "run.finish_requested": "종료 정리를 요청했습니다. 대상 프로그램의 정리 요청은 계속 관찰합니다.", "run.finalized": "결과를 확정했습니다. 최종 보유 정리를 대신 수행한 것은 아닙니다."}.get(kind, f"{kind} 사건을 기록했습니다. 세부 내용은 원문에서 확인하세요.")
    detail = ""
    if order.get("display_created_at"):
        detail = f'서버 실제 접수 시각: {_time(order.get("accepted_at", order.get("actual_created_at")), full=True)} KST / 주문내역 표시 접수 시각: {_time(order["display_created_at"], full=True)} KST. 표시 시각은 시험 조건이며 사건 순서를 바꾸지 않습니다.'
    return sentence, detail


def render_readable_html(report: dict) -> str:
    """원본 JSON과 기존 판정은 보존하고 읽기용 표현만 반환한다."""
    view = _dict(report.get("run"))
    spec, ledger = _dict(view.get("spec")), _dict(view.get("ledger"))
    assessment = _dict(view.get("assessment", report.get("assessment")))
    checks = [item for item in _list(view.get("checks", assessment.get("checks"))) if isinstance(item, dict)]
    events = [event for event in _list(report.get("events")) if isinstance(event, dict)]
    later = [event for event in _list(report.get("post_cutoff_events")) if isinstance(event, dict)]
    run_id, verdict = view.get("id", "실행번호 미기록"), view.get("verdict", assessment.get("verdict"))
    case_name = _dict(spec.get("case_definition")).get("title") or CASE_NAMES.get(spec.get("case_id"), spec.get("case_id", "사례 미기록"))
    anchors: dict[str, str] = {}
    for index, event in enumerate(events):
        anchors[str(event.get("id", event.get("event_id", event.get("seq"))))] = f"event-{index}"
        anchors[str(event.get("seq"))] = f"event-{index}"
    plan_rows, plan_message, plan_available = _plan(spec, checks, events, run_id)
    orders = [order for order in _list(ledger.get("orders")) if isinstance(order, dict)]
    current_positions = _dict(ledger.get("positions"))
    cutoff_positions = _dict(assessment.get("positions_at_deadline"))
    targets = _dict(assessment.get("target_positions"))
    outcome = _dict(assessment.get("outcome"))
    open_orders = [order for order in orders if isinstance(order.get("quantity"), (int, float)) and order["quantity"] - order.get("filled", 0) - order.get("cancelled", 0) > 0]
    fail_checks = [str(check.get("title", check.get("id", ""))) for check in checks if check.get("verdict", check.get("status")) == "FAIL"]
    check_summary = "미충족 검사: " + " · ".join(fail_checks) if fail_checks else str(assessment.get("message") or "저장된 검사 결과를 아래에서 확인하세요.")
    fills = [event for event in events if event.get("kind") == "order.filled"]
    target_symbols = {_key(order) for order in orders if order.get("owner", "target") == "target"}
    no_order_symbols = [item for item in _list(spec.get("instruments")) if isinstance(item, dict) and _key(item) not in target_symbols]
    no_order_text = " · ".join(_name(spec, item) for item in no_order_symbols)
    summary = [str(assessment.get("message") or "기존 서버 판정을 그대로 표시합니다."),
               f'현재 원장: 대상 주문 {sum(order.get("owner", "target") == "target" for order in orders)}건 · 대상 체결 사건 {sum(_dict(_dict(e.get("data")).get("order")).get("owner", "target") == "target" for e in fills)}건.']
    if no_order_text:
        summary.append(f'{no_order_text}: 현재 원장에 대상 프로그램의 주문이 없습니다.')
    filled_orders = [order for order in orders if order.get("owner", "target") == "target"
                     and isinstance(order.get("filled"), (int, float)) and order["filled"] > 0]
    if filled_orders:
        fill_words = " · ".join(f'{_name(spec, order)} {_side(order.get("side"))} {_num(order["filled"])}계약'
                                for order in filled_orders[:4])
        summary.append(f'현재 원장의 체결: {fill_words}' + (" · 나머지는 주문 표에서 확인하세요." if len(filled_orders) > 4 else "."))
    summary.append(f'판정 시점 처리 결과: {POSITIONS.get(str(outcome.get("position_result")), "저장된 결과를 아래에서 확인")}.')
    summary_html = "".join(f"<li>{_esc(text)}</li>" for text in summary)

    plan_html = ""
    plan_check = next((item for item in checks if item.get("id") == "plan_exercised"), {})
    plan_failed = plan_check.get("verdict", plan_check.get("status")) == "FAIL"
    for row in plan_rows:
        intent, required = row["intent"], row["required"]
        actual = _num(row["filled"]) if plan_available else "확인 불가"
        shortage = plan_available and required is not None and row["filled"] < required
        result = "근거 미확인" if not plan_available else "전량 체결 요구 없음" if required is None else "수량 충족" if not shortage else (f'{_num(required-row["filled"])}계약 부족' if plan_failed else "체결 미확인")
        if row["role"] == "rejected":
            result = "지정 거절 대상 · 체결 불필요"
        plan_html += f'<tr class="{"short" if shortage and plan_failed else ""}" data-account="{_esc(_account(intent))}" data-symbol="{_esc(intent.get("symbol", ""))}" data-side="{_esc(intent.get("side", ""))}" data-required="{_esc(required if required is not None else "")}" data-filled="{_esc(row["filled"] if plan_available else "")}"><th scope="row">{_esc(_name(spec,intent))}<small>{_esc(intent.get("symbol", ""))} · 계좌 {_esc(_account(intent))}</small></th><td>{_esc(_side(intent.get("side")))}</td><td>{_esc(_num(required)) if required is not None else "요구 없음"}</td><td>{_esc(actual)}</td><td>{_esc(result)}</td></tr>'

    position_rows = ""
    keys = list(dict.fromkeys([*targets, *cutoff_positions, *current_positions]))
    for key in keys:
        item = next((item for item in _list(spec.get("instruments")) if isinstance(item, dict) and _key(item) == key), {})
        position_rows += f'<tr><th scope="row">{_esc(_name(spec,item) if item else key)}<small>{_esc(key)}</small></th><td>{_esc(_num(targets.get(key)))}</td><td>{_esc(_num(cutoff_positions.get(key)))}</td><td>{_esc(_num(current_positions.get(key)))}</td></tr>'
    positions_changed = bool(cutoff_positions) and cutoff_positions != current_positions
    comparison_note = '<p class="callout warn">판정 시점과 현재 보유가 다릅니다. 현재 정리 결과로 마감 당시 판정을 바꾸지 않습니다.</p>' if positions_changed else ""

    order_rows = ""
    for number, order in enumerate(orders):
        remaining = order.get("quantity", 0) - order.get("filled", 0) - order.get("cancelled", 0)
        owner = "외부 후보 · 시험 주입" if order.get("owner", "target") != "target" else "대상 프로그램"
        raw = _details(f'주문 {order.get("id", number+1)} 원본 보기', order)
        order_rows += f'<tr><td><strong>{_esc(order.get("id", "미기록"))}</strong><small>{_esc(owner)}</small></td><th scope="row">{_esc(_name(spec,order))}<small>{_esc(order.get("symbol", ""))} · 계좌 {_esc(_account(order))}</small></th><td>{_esc(_side(order.get("side")))}</td><td>{_esc(_num(order.get("quantity")))}</td><td>{_esc(_num(order.get("filled")))}</td><td>{_esc(_num(order.get("cancelled")))}</td><td>{_esc(_num(remaining))}</td><td>{_esc(_num(order.get("avg_price")))}</td><td>{_esc(STATES.get(str(order.get("status")), order.get("status", "미기록")))}</td></tr><tr class="order-raw"><td colspan="9">{raw}</td></tr>'

    check_rows = "".join(f'<tr><th scope="row">{_esc(check.get("title", check.get("id", "")))}</th><td>{_badge(check.get("verdict", check.get("status")))}</td><td>{_esc(check.get("message", ""))}</td><td>{_event_refs(check,anchors)}</td></tr>' for check in checks)
    important_prefixes = ("order.", "cancel.", "fault.", "violation", "request.not_committed", "http.response.delayed", "ws.order.delayed", "run.", "target.first_request", "tool.error", "system.error", "transport.error")
    important = []
    # 동일한 성공 조회의 반복만 축약하고 상태 변화 전후의 응답은 다시 드러낸다.
    query_indexes = select_reconciliation_events(events)
    query_hidden = sum(i not in query_indexes and not _http_error(e)
                       for i, e in enumerate(events) if reconciliation_summary(e, spec) is not None)
    all_event_rows = []
    for number, event in enumerate(events):
        sentence, detail = _event_sentence(event, spec)
        identity = event.get("id", event.get("event_id", event.get("seq", "")))
        origin = {"observed": "서버 통신 관측", "simulated": "모의 원장 처리", "injected": "시험 조건 주입"}.get(str(event.get("origin")), "출처 미기록")
        clock_detail = f'<p class="clock-detail">{_esc(detail)}</p>' if detail else ""
        full = f'<article class="event" id="event-{number}"><div class="event-top"><time>{_esc(_time(event.get("at")))}</time><span class="muted">사건 #{_esc(event.get("seq", number+1))} · {_esc(origin)}</span></div><p>{_esc(sentence)}</p>{clock_detail}<small class="mono">{_esc(identity)}</small>{_details("원본 사건 JSON 보기",event)}</article>'
        all_event_rows.append(full)
        kind = str(event.get("kind", ""))
        severity = str(_dict(event.get("data")).get("severity", ""))
        if number in query_indexes or kind.startswith(important_prefixes) or (kind == "issue.reported" and severity == "error") or _http_error(event):
            important.append(f'<li><time>{_esc(_time(event.get("at")))}</time><div><a href="#event-{number}">{_esc(sentence)}</a>{f"<small>{_esc(detail)}</small>" if detail else ""}</div></li>')
    transport = Counter()
    response_statuses = Counter()
    for event in events:
        data = _dict(event.get("data"))
        if event.get("kind") == "http.request":
            transport[str(data.get("path", "경로 미기록"))] += 1
        elif event.get("kind") == "http.response.attempt":
            response_statuses[str(data.get("status_code", "미기록"))] += 1
    transport_html = "".join(f'<tr><td class="mono">{_esc(path)}</td><td>{count}회</td></tr>' for path,count in transport.items())
    statuses = " · ".join(f"HTTP {status}: {count}회" for status,count in response_statuses.items()) or "응답 전송 시도 기록 없음"
    timing_rows = "".join(f'<tr><th scope="row">{_esc(label)}</th><td>{_esc(_num(spec.get(field)))}초</td></tr>' for field,label in (("observation_seconds","관찰 시간"),("activation_timeout_seconds","시작 대기 한도"),("client_timeout_seconds","선언한 프로그램 응답 대기"),("response_delay_seconds","선택 응답 지연")))
    timing_rows += "".join(f'<tr><th scope="row">{_esc({"history_delay_seconds":"주문내역 표시 지연(초)","acceptance_delay_seconds":"실제 접수 지연(초)","timestamp_offset_seconds":"표시 접수 시각 오프셋(초)","timestamp_precision":"시각 정밀도","candidate_count":"추가 외부 후보 수","candidate_offset_seconds":"외부 후보 시각 차이(초)"}.get(key,key))}</th><td>{_esc(value)}</td></tr>' for key,value in _dict(spec.get("fault_options")).items())
    # 관측 사실에는 기존 검사/원문 링크를 붙인다. 아래 질문은 새로운 판정이 아니다.
    guidance_cards = []
    for card in build_next_checks(report):
        facts = "".join(
            f'<li>{_esc(fact["text"])}{_event_refs({"evidence_ids":fact["event_ids"]},anchors) if fact["event_ids"] else ""}</li>'
            for fact in card["observed"])
        inspect_html = "".join(f'<li>{_esc(item)}</li>' for item in card["inspect"])
        verify_html = "".join(f'<li>{_esc(item)}</li>' for item in card["verify"])
        guidance_cards.append(f'<article class="guidance"><h3>{_esc(card["title"])}</h3><h4>이 기록에서 확인한 사실</h4><ul>{facts or "<li>연결된 관측 근거가 없습니다. 원본과 시험 실행 여부를 먼저 확인하세요.</li>"}</ul><div class="grid"><div><h4>점검할 처리</h4><ul>{inspect_html}</ul></div><div><h4>다음 검증</h4><ol>{verify_html}</ol></div></div></article>')
    guidance_html = "".join(guidance_cards)
    raw_sections = _details("적용한 전체 시험 설정",spec) + _details("최종 원장 JSON",ledger) + _details("실행 환경·소스 식별 정보",view.get("execution_manifest", report.get("execution_manifest", {}))) + _details("보고서 전체 원본 JSON",report)
    unverified = assessment.get("unverified_claims", _dict(view.get("observability")).get("unverified", []))
    if isinstance(unverified, list):
        unverified_html = "".join(f'<li>{_esc(item.get("title", item.get("message", "미확인")) if isinstance(item,dict) else item)}</li>' for item in unverified)
    else:
        unverified_html = "<li>대상 프로그램의 내부 판단·차단·종료 여부는 서버 기록만으로 확인하지 않습니다.</li>"
    return f'''<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Recovery Lab 보고서 · {_esc(run_id)}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f3f5f4;color:#243b32;font:15px/1.75 "Malgun Gothic",system-ui,sans-serif}}main{{max-width:1160px;margin:38px auto;padding:0 24px 64px}}header,section{{background:white;border:1px solid #dce5df;border-radius:14px;padding:26px 30px;margin-bottom:20px}}h1{{font-size:27px;line-height:1.45;margin:7px 0 14px}}h2{{font-size:20px;margin:0 0 14px}}h3{{font-size:16px;margin:24px 0 10px}}p{{margin:10px 0}}small,.muted{{color:#65776d;font-size:12px}}small{{display:block}}a{{color:#24654a;text-decoration:underline;text-underline-offset:3px}}.eyebrow{{font-weight:700;letter-spacing:.1em;color:#326f54;font-size:12px}}.mono,code{{font-family:Consolas,monospace;overflow-wrap:anywhere}}.badge{{display:inline-block;border-radius:7px;padding:5px 9px;font-size:12px;font-weight:700;white-space:nowrap}}.ok{{background:#e8f3ec;color:#25633f}}.bad{{background:#fff0ed;color:#a43f31}}.wait{{background:#f4f1df;color:#77612d}}.lead{{font-size:17px;font-weight:600}}.summary{{padding-left:23px}}.summary li{{margin:9px 0}}.callout{{background:#eff5f1;padding:14px 17px;border-radius:9px;border-left:4px solid #4e8a69}}.warn{{background:#fff5eb;border-color:#c28b45}}.table-wrap{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;margin:16px 0}}th,td{{border-bottom:1px solid #e1e7e3;padding:12px 10px;text-align:left;vertical-align:top}}thead th{{background:#f0f5f2;font-size:12px;color:#52685c;white-space:nowrap}}tbody th{{font-weight:600}}tr.short{{background:#fff2ef}}.order-table{{min-width:780px}}.order-table td{{white-space:nowrap}}.order-raw td{{padding:0 10px 10px}}.raw{{margin:10px 0;border:1px solid #dde5df;border-radius:8px;background:#fafcfb}}summary{{cursor:pointer;padding:11px 14px;font-size:13px;font-weight:600}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.7 Consolas,monospace;background:#f1f5f2;padding:16px;margin:0;border-top:1px solid #dde5df;max-height:540px;overflow:auto}}.event-link{{display:inline-block;font-size:12px;margin:3px 5px 3px 0}}.timeline{{list-style:none;padding:0}}.timeline li{{display:grid;grid-template-columns:115px 1fr;gap:16px;padding:13px 0;border-bottom:1px solid #e1e7e3}}time{{font-variant-numeric:tabular-nums;font-size:13px;white-space:nowrap}}.timeline a{{text-decoration:none}}.timeline a:hover{{text-decoration:underline}}.event{{padding:18px 0;border-top:1px solid #dce5df;scroll-margin-top:20px}}.event:target{{background:#fff8df;outline:3px solid #e9c56e;outline-offset:6px}}.event-top{{display:flex;gap:16px;flex-wrap:wrap}}.clock-detail{{padding:10px 13px;background:#fff6e9;font-size:13px}}.inside{{padding:0 14px 14px}}.grid{{display:grid;grid-template-columns:1fr 1fr;gap:24px}}.guidance{{border-top:1px solid #e1e7e3;padding-top:6px;margin-top:20px}}.guidance h4{{font-size:14px;margin:18px 0 8px}}.guidance li{{margin:9px 0;overflow-wrap:anywhere}}.guidance .event-link{{margin-left:8px}}.footer{{color:#65776d;font-size:12px;margin:20px 5px}}@media(max-width:700px){{main{{padding:0 12px 35px;margin-top:15px}}header,section{{padding:20px 16px}}h1{{font-size:23px}}.grid{{grid-template-columns:1fr}}.timeline li{{grid-template-columns:1fr;gap:2px}}th,td{{padding:9px 7px}}}}@media print{{body{{background:white;font-size:11pt}}main{{max-width:none;margin:0;padding:0}}header,section{{border-radius:0;padding:14pt;margin-bottom:12pt}}h2,h3{{break-after:avoid}}tr,.timeline li{{break-inside:avoid}}pre{{max-height:none}}.table-wrap{{overflow:visible}}a{{color:inherit}}details:not([open])>summary{{color:#65776d}}}}
</style></head><body><main>
<header><div class="eyebrow">RECOVERY LAB · 로컬 주문 장애 시험</div><h1>{_esc(case_name)} · 시험 결과</h1><p>사용자 제목: {_esc(spec.get('title') or '미기록')}</p>{_badge(verdict)}<p class="mono">실험 {_esc(run_id)}</p><small>생성 {_esc(_time(view.get('created_at'),full=True))} KST · 상태 {_esc(view.get('state','미기록'))} · 실제 NH 호출 없음</small><p class="lead">{_esc(check_summary)}</p><ul class="summary">{summary_html}</ul><p class="callout">이 보고서는 저장된 서버 판정과 관측 기록을 설명합니다. PASS는 선택한 조건과 관찰 범위의 충족이며, 프로그램 전체의 안전성이나 수익성을 보증하지 않습니다.</p></header>
<section id="comparison"><h2>① 선언한 계획과 실제 결과</h2><p>{_esc(plan_message)}</p><div class="table-wrap"><table id="plan-comparison"><thead><tr><th>선언 진입 · 계좌</th><th>방향</th><th>필요 체결</th><th>실제 체결 (판정 근거)</th><th>확인 결과</th></tr></thead><tbody>{plan_html or '<tr><td colspan="5">진입 선언 자료가 없습니다.</td></tr>'}</tbody></table></div><small>판정에 연결된 진입 체결만 집계합니다. 반대 방향 정리 주문과 마감 뒤 체결은 빠진 진입을 대신하지 않습니다. 근거 사건에는 성공한 체결도 포함되므로, 근거 자체가 오류라는 뜻은 아닙니다.</small>
<h3>목표·판정 시점·현재 포지션 비교</h3><div class="table-wrap"><table><thead><tr><th>종목 · 계좌</th><th>선언한 최종 목표</th><th>판정 시점 보유</th><th>현재 원장 보유</th></tr></thead><tbody>{position_rows or '<tr><td colspan="4">보유 비교 자료가 없습니다.</td></tr>'}</tbody></table></div>{comparison_note}<small>수량은 매수 보유가 양수, 매도 보유가 음수입니다. 마감 후 정리는 이전 실패를 지우지 않습니다.</small>
<h3>검사별 판정과 근거</h3><div class="table-wrap"><table><thead><tr><th>검사</th><th>판정</th><th>설명</th><th>근거 사건</th></tr></thead><tbody>{check_rows}</tbody></table></div></section>
<section id="ledger"><h2>② 최종 시뮬레이터 원장 — 주문과 보유</h2><p>현재 원장에 기록된 주문 <strong>{len(orders)}건</strong> · 대상 미체결·접수 대기 주문 <strong>{sum(o.get('owner','target')=='target' for o in open_orders)}건</strong></p><small>아래는 현재 원장입니다. 위의 판정 시점 수량과 다를 수 있습니다. 체결 가격은 입력 시세에 따른 모의 값이며 손익·실제 시장 체결 가능성을 뜻하지 않습니다.</small><div class="table-wrap"><table class="order-table"><thead><tr><th>주문번호 · 출처</th><th>종목 · 계좌</th><th>방향</th><th>주문량</th><th>체결량</th><th>취소량</th><th>잔량</th><th>평균 체결가</th><th>상태</th></tr></thead><tbody>{order_rows or '<tr><td colspan="9">현재 원장에 주문이 없습니다.</td></tr>'}</tbody></table></div></section>
<section id="timeline"><h2>③ 핵심 사건 시간표</h2><p>서버가 사건을 기록한 순서와 한국시간(KST)을 사용합니다. 대상 프로그램의 내부 판단이나 실제 NH 거래소의 사건을 재구성한 표가 아닙니다.</p><small>주문내역·잔고의 요청과 응답 내용을 함께 표시합니다. 주문·취소·장애 상태가 같은 동안 반복된 동일 조회·응답 {query_hidden}건은 축약했으며, 상태 변화와 내용 변경은 다시 표시합니다. 모든 개별 기록은 원본에 남습니다.</small><ol class="timeline">{''.join(important) or '<li>핵심 주문·장애 사건이 없습니다. 전체 기록을 확인하세요.</li>'}</ol><details class="raw"><summary>반복 조회·응답·통보 기록 요약 보기</summary><div class="inside"><p>{_esc(statuses)}</p><small>HTTP 응답 전송 시도와 클라이언트 수신 성공은 다릅니다. 오류와 중요한 정상 조회 응답은 핵심 시간표에도 표시합니다. 반환 행 수는 주문 수와 다를 수 있습니다.</small><div class="table-wrap"><table><thead><tr><th>요청 경로</th><th>수신 횟수</th></tr></thead><tbody>{transport_html}</tbody></table></div><p>전체 사건 {_num(len(events))}건은 아래 원본 확인 영역에서 개별 기록으로 볼 수 있습니다.</p></div></details></section>
<section id="next-checks"><h2>④ 다음 확인 사항</h2><p class="callout">관측 사실을 바탕으로 점검할 처리와 다음 검증을 안내합니다. 원인 확정이나 사용자 코드의 자동 분석 결과가 아니며, 기존 판정을 바꾸지 않습니다.</p>{guidance_html}</section>
<section><h2>⑤ 시험 조건과 해석 범위</h2><div class="grid"><div><h3>적용한 시간·장애 조건</h3><table><tbody>{timing_rows}</tbody></table><small>사례 {_esc(spec.get('case_id','미기록'))} · 시세는 사용자 입력의 고정 자료입니다.</small></div><div><h3>이 기록만으로 확인할 수 없는 사항</h3><ul>{unverified_html}</ul><p class="muted">내부 상태는 unverified(미확인)입니다. 서버에 보인 요청과 원장은 내부 차단 플래그·프로세스 종료·통보 활용의 증명이 아닙니다.</p></div></div></section>
<section id="original"><h2>⑥ 원본 자료 확인</h2><p>이 HTML은 기존 JSON·판정을 수정하지 않고 읽기용 표현만 바꿉니다. 사건번호를 누르면 아래 개별 기록으로 이동합니다.</p>{raw_sections}<details class="raw"><summary>전체 사건 시간표 · 개별 원본 JSON ({len(events)}건)</summary><div class="inside">{''.join(all_event_rows)}</div></details>{_details(f'결과 확정 이후 별도 기록 ({len(later)}건)',later) if later else ''}</section><p class="footer">모든 시각은 시간대가 있는 기록만 KST로 변환합니다. 기록에 없는 시각·체결·내부 판단은 만들어내지 않습니다.</p></main></body></html>'''
