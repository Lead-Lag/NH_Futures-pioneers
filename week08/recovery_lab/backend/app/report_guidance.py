"""HTML 보고서용 통신 요약과 다음 확인 안내. 판정 엔진과 독립된 읽기 전용 코드다.

입력은 저장된 시험 명세와 서버 사건뿐이다. 사용자의 코드·로그·내부 상태를
읽었다고 가정하지 않는다. 여기의 질문과 재검증 제안은 실패 원인 확정이 아니며,
기존 checks/verdict를 다시 계산하거나 원장 값을 수정하지 않는다.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, InvalidOperation
import json
from typing import Any


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _endpoint(event: dict) -> str:
    return str(_dict(event.get("data")).get("path", "")).rstrip("/").rsplit("/", 1)[-1]


def _number(value: Any) -> str:
    if value is None or value == "":
        return "미기록"
    try:
        number = Decimal(str(value))
        return format(number, ",f") if number.is_finite() else str(value)
    except (InvalidOperation, TypeError, ValueError):
        return str(value)


def _side(value: Any) -> str:
    return {"1": "매수", "2": "매도", "BUY": "매수", "SELL": "매도"}.get(str(value), "방향 미기록")


def _instrument(spec: dict, symbol: Any, account: Any = None) -> str:
    """계좌가 응답에 없을 때 종목만으로 여러 계좌 중 하나를 임의 선택하지 않는다."""
    matches = [item for item in _list(spec.get("instruments")) if isinstance(item, dict)
               and str(item.get("symbol", "")) == str(symbol)
               and (not account or str(item.get("account_id") or "default") == str(account))]
    names = {str(item.get("name") or symbol) for item in matches}
    return f'{next(iter(names))} ({symbol})' if len(names) == 1 and next(iter(names)) != str(symbol) else str(symbol or "종목 미기록")


def _clock(value: Any) -> str:
    """공개 응답의 정밀도를 그대로 보존한다. 임의 날짜·밀리초를 보충하지 않는다."""
    text = str(value or "")
    if len(text) >= 6 and text.isdigit():
        return f"{text[:2]}:{text[2:4]}:{text[4:6]}" + (f".{text[6:]}" if len(text) > 6 else "")
    return text or "빈 값"


def reconciliation_summary(event: dict, spec: dict) -> str | None:
    """주문내역·잔고의 실제 요청/응답 필드를 설명한다. 클라이언트 수신은 추론하지 않는다.

    국내 주문내역은 개별 체결별 행, 해외는 누적 행이므로 모두 '행'으로 센다.
    부분 체결 행을 합산하여 새 판정을 만들지 않으며, 페이지 한 쪽의 빈 목록을
    계좌 전체의 주문/보유 부재라고 부르지 않는다.
    """
    endpoint = _endpoint(event)
    if endpoint not in {"order-history", "open-interest"}:
        return None
    data, kind = _dict(event.get("data")), event.get("kind")
    label = "주문내역 조회" if endpoint == "order-history" else "잔고 조회"
    if kind == "http.request":
        account = f' · 시험 계좌 {data["account_id"]}' if data.get("account_id") else ""
        page = _dict(data.get("body")).get("nxt_key")
        paging = " · 이어받기 요청" if page not in {None, "", "0", "99999999"} else ""
        return f"{label} 요청을 받았습니다{account}{paging}."
    if kind != "http.response.attempt":
        return None
    status, body = data.get("status_code"), _dict(data.get("body"))
    lead = f"{label} 응답 전송 시도 · HTTP {status if status is not None else '미기록'}"
    try:
        success = 200 <= int(status) < 300
    except (TypeError, ValueError, OverflowError):
        success = False
    if not success:
        return lead + ". 조회 성공 여부와 대상 프로그램의 수신·활용은 확인하지 못했습니다."
    rows = body.get("Occurs1")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        return lead + ". 목록 형식이 없거나 해석할 수 없습니다. 빈 조회로 간주하지 않습니다."
    snippets = []
    overseas = "/overseas/" in str(data.get("path", ""))
    for row in rows[:3]:
        symbol = _instrument(spec, row.get("occurs1_sym"), data.get("account_id"))
        direction = _side(row.get("occurs1_trd_tp" if overseas else "occurs1_trd_div"))
        if endpoint == "order-history":
            filled_label = "누적 체결" if overseas else "이 행의 체결"
            snippets.append(
                f'{row.get("occurs1_ord_no") or "주문번호 미기록"} · {symbol} {direction} · '
                f'주문 {_number(row.get("occurs1_ord_qty"))} / {filled_label} {_number(row.get("occurs1_exec_qty"))} / '
                f'잔량 {_number(row.get("occurs1_ord_rem_qty" if overseas else "occurs1_rem_ord_qty"))}계약 · '
                f'상태 {row.get("occurs1_ord_sts_nm") or row.get("occurs1_ord_sts") or "미기록"} · '
                f'표시 접수 시각 {_clock(row.get("occurs1_ord_rcv_tm" if overseas else "occurs1_exch_rcv_tm"))}')
        else:
            snippets.append(f'{symbol} {direction} 보유 {_number(row.get("occurs1_opint_qty"))}계약')
    content = " / ".join(snippets) if snippets else "이 응답 페이지의 목록이 비어 있습니다"
    if len(rows) > 3:
        content += f" / 나머지 {len(rows)-3}행은 원본에서 확인"
    page = body.get("nxt_key")
    more = page not in {None, "", "0"}
    tail = " 다음 페이지가 있어 전체 조회 완료로 단정하지 않습니다." if more else ""
    if not rows and endpoint == "order-history":
        tail += " 빈 목록만으로 주문 미접수·거절을 확정하지 않습니다."
    elif not rows:
        tail += " 해당 응답의 조회 범위만 설명하며 원장 전체 무포지션 판정과 구별합니다."
    return f"{lead} · 반환 {len(rows)}행. {content}.{tail} 수신·활용 여부는 미확인입니다."


def select_reconciliation_events(events: list[dict]) -> set[int]:
    """핵심 시간표에 올릴 조회 사건의 원래 인덱스 집합을 돌려준다.

    주문·취소·장애 상태가 바뀌면 동일 응답도 다시 표시한다. 그 사이의 완전히
    같은 성공 응답은 첫/마지막만 표시하고 전체 사건은 원문에 남긴다. 다른 계좌의
    동시 요청은 안전하게 대응시킬 수 없으므로 생략하지 않는다. 시간 오프셋이나
    HHMMSS를 정렬 기준으로 사용하지 않고 저장된 사건 순서를 유지한다.
    """
    chosen: set[int] = set()
    pending: dict[tuple, list[int]] = defaultdict(list)
    last: dict[tuple, tuple] = {}
    trailing: dict[tuple, tuple] = {}
    request_edges: dict[tuple, list[int]] = defaultdict(list)
    epoch = 0
    for index, event in enumerate(events):
        kind, data = str(event.get("kind", "")), _dict(event.get("data"))
        if kind.startswith(("order.", "cancel.", "fault.", "request.not_committed")):
            epoch += 1
        if _endpoint(event) not in {"order-history", "open-interest"}:
            continue
        channel = (str(data.get("method", "POST")), str(data.get("path", "")))
        if kind == "http.request":
            pending[channel].append(index)
            key = (*channel, str(data.get("account_id", "")))
            request_edges[key].append(index)
        elif kind == "http.response.attempt":
            requests = pending.pop(channel, [])
            # 아래 요청 연결은 화면 선택용이다. 계좌·주문 소유권의 판정에는 쓰지 않는다.
            if data.get("account_id") is not None:
                scope = (str(data["account_id"]),)
            elif len(requests) == 1:
                scope = (str(_dict(events[requests[0]].get("data")).get("account_id", "")),)
            else:
                scope = ("unpaired", index) if requests else ("unpaired",)
            key = (*channel, *scope)
            signature = (epoch, json.dumps({"status": data.get("status_code"), "body": data.get("body"),
                         "request_bodies": [_dict(events[i].get("data")).get("body") for i in requests]},
                         ensure_ascii=False, sort_keys=True, default=str))
            if last.get(key) != signature:
                # A,A,B에서 직전 A도 남긴다. 내용이 바뀌는 경계의 마지막 조회를 숨기지 않는다.
                if key in trailing:
                    previous_index, previous_requests = trailing[key]
                    chosen.update([previous_index, *previous_requests])
                chosen.update([index, *requests])
            last[key], trailing[key] = signature, (index, requests)
    for index, requests in trailing.values():
        chosen.update([index, *requests])
    for indexes in pending.values():
        chosen.update(indexes)  # 응답이 기록되지 않은 조회 요청도 숨기지 않는다.
    for indexes in request_edges.values():
        chosen.update([indexes[0], indexes[-1]])
    return chosen


# 사례별 점검 질문이다. 특정 실행기나 week04 구현을 안다고 가정하지 않는다.
CASE_GUIDANCE = {
    "timestamp_boundary": (
        "응답 불명 주문의 시각·후보 비교", [
            "응답이 불명확한 주문을 찾을 때 PC의 전송 시각과 표시 접수 시각을 같은 시계·정밀도로 엄격하게 비교하는지 확인하세요. 시각 허용 범위를 넓히더라도 계좌·종목·방향·수량과 후보가 하나인지 함께 확인해야 합니다.",
            "주문내역 응답 내용과 그 뒤의 후속 진입·정리 주문 분기를 확인하세요. 이 기록만으로 시각 필터가 원인이라고 단정할 수는 없습니다."], [
            "응답·통보 지연을 같은 값으로 고정하고, 표시 접수 시각 오프셋만 0초와 이번 값으로 바꿔 비교하세요. 다른 조건을 유지한 대조 실험입니다.",
            "같은 사례에서 시각의 앞섬·늦음과 초 단위 정밀도를 비교하세요. 외부 후보 보호는 ‘응답 불명 주문 후보 여러 개’ 사례로 별도 확인합니다. 시각 변형과 후보 주입을 동시에 시험하려면 추가 사례 구성이 필요합니다.",
            "수정 후 정상 왕복도 다시 실행해 선언한 진입과 정리를 별도로 확인하세요."]),
    "history_visibility_delayed": (
        "빈 주문내역과 잔고의 비교", [
            "한 번의 빈 주문내역을 미접수·주문 실패로 확정하는지, 대기·재조회·다음 페이지를 어떻게 처리하는지 확인하세요.",
            "잔고 조회에 나타난 보유를 응답 불명 주문 후보 및 추가 주문 판단과 어떻게 비교하는지 확인하세요. 조회 요청의 관측만으로 내부에서 비교했다고 알 수는 없습니다."], [
            "이 사례에서 양수인 표시 지연을 조회 대기시간 미만·초과로 바꿔 비교하세요. 표시 지연 0초는 이 사례에서 허용하지 않으므로, ‘접수 후 응답 유실’로 주문내역을 즉시 제공하는 대조 실험을 만드세요. 정상 왕복도 별도로 확인합니다.",
            "주문내역에 늦게 나타나는 경우와 접수 전 요청 유실을 구별하는지 재검증하세요.",
            "후보가 여러 개인 조건은 ‘응답 불명 주문 후보 여러 개’ 사례로 별도 실행해 가장 최근 주문을 선택하다가 다른 주문을 포함하지 않는지 확인하세요."]),
    "accepted_response_lost": (
        "접수됐으나 응답이 불명확한 주문의 추적", [
            "응답 타임아웃을 주문 실패로 취급해 재전송하는지, 주문내역·잔고를 확인하는 경로를 점검하세요.",
            "늦은 응답·실시간 통보·재조회가 같은 체결을 중복 반영하지 않는지 확인하세요. 서버 관측만으로 그 내부 처리를 단정하지 않습니다."], [
            "이 사례는 응답 지연이 클라이언트 대기시간을 초과해야 합니다. 초과 범위에서 지연을 바꿔 비교하고, 지연 없는 동작은 정상 왕복으로 별도 확인하세요. 타임아웃 미만 지연까지 비교하려면 추가 시험 구성이 필요합니다.",
            "접수 전 요청 유실을 대조 실험으로 실행해 미확정 상태에서 신규 주문을 중복 제출하지 않는지 확인하세요."]),
    "cancel_fill_race": (
        "취소 요청과 최종 확정·체결 수량의 처리", [
            "취소 요청·접수와 취소 확정을 구별하는지 확인하세요. 취소 거절을 원주문 거절로 처리하지 않는지도 점검합니다.",
            "취소와 체결 순서가 바뀌어도 이미 확인한 체결량을 지우거나 같은 보유에 정리 주문을 중복 제출하지 않는지 확인하세요."], [
            "부분 체결을 포함한 취소 직전 체결과 취소·청산 요청 반복을 비교하세요.",
            "체결량과 잔량을 재조회해 과도한 반대 주문이 남지 않는지 확인하세요."]),
    "second_leg_rejected_restore": (
        "지정 다리 거절 뒤 남은 노출의 정리", [
            "먼저 체결된 다리의 보유를 파악해 거절 후 재시도와 정리 수량을 제한하는지 확인하세요.",
            "복원 실패 때의 내부 차단 상태는 별도 확인이 필요합니다. 최종 잔고만으로 BROKEN이나 신규 주문 차단 작동을 증명할 수는 없습니다."], [
            "거절 대상 다리를 바꾸고 선행 다리가 부분 체결된 경우도 비교하세요.",
            "정리 주문도 거절·지연하는 조건을 별도 시험으로 구성할 수 있다면, 남은 노출과 추가 주문 여부를 확인하세요."]),
    "ambiguous_order_candidates": (
        "비슷한 후보 중 자기 주문의 식별", [
            "최신 주문이나 가까운 시각만으로 자기 주문을 확정하는지, 후보가 여러 개면 미확정 상태를 유지하는지 확인하세요.",
            "다른 프로그램·수동 주문을 취소하거나 자기 보유로 계산하지 않는지 확인하세요."], [
            "이 사례에서 외부 후보 1개·여러 개를 비교하세요. 외부 후보 0개인 대조군은 ‘접수 후 응답 유실’ 사례로 실행합니다.",
            "현재 지원하는 후보 시각 차이를 바꿔 외부 후보 주문과 보유의 보호를 확인하세요. 후보 수량·방향을 다르게 주입하는 시험은 현재 입력으로 지원하지 않으므로 추가 사례 구성이 필요합니다."]),
    "acceptance_delayed": (
        "번호 발급 뒤 접수 대기와 늦은 체결", [
            "주문번호 발급·접수 대기·최종 거절을 구별하는지 확인하세요. 짧은 대기만으로 실패를 확정하거나 중복 재주문하지 않는지 점검합니다.",
            "접수 대기 중 취소 거절을 종료로 취급하지 않고 이후 접수·체결을 계속 관찰하는지 확인하세요."], [
            "실제 접수 지연을 대기시간보다 길게 하고 취소 거절 후 체결되는 조건을 비교하세요.",
            "접수 대기가 남은 채 종료할 때 기존 검사의 미체결·접수 대기와 최종 보유를 따로 확인하세요."]),
    "request_lost_before_acceptance": (
        "접수 전 요청 유실과 접수 후 응답 유실의 구별", [
            "서버 미접수 상황에서도 응답 불명이 발생합니다. 조회를 확인하기 전에 후속 다리나 중복 주문을 제출하는지 점검하세요.",
            "이 시험은 진입 전량 체결을 요구하지 않습니다. 미접수·초기 보유 유지를 복원 주문 성공과 구별해 확인합니다."], [
            "같은 주문 계획으로 접수 후 응답 유실도 실행해 원장에 주문이 있는 경우와 없는 경우를 비교하세요.",
            "정상 실행도 확인해 통신이 성공했는데 주문하지 않는 변경이 생기지 않았는지 확인하세요."]),
    "normal_round_trip": (
        "정상 진입과 정리를 나눠 확인", [
            "선언한 진입 체결과 반대 방향 정리 주문을 구별하고 최종 0만으로 진입 완료를 판단하지 않는지 확인하세요."], [
            "장애 대응을 수정한 후 같은 정상 왕복을 실행해 진입·정리·미체결 검사를 확인하세요.",
            "정상 결과를 보관하고 장애 시험에서는 주문 계획과 목표를 맞춰 비교하세요."]),
    "normal_hold": (
        "보유 목표와 대상 프로그램의 종료 방침", [
            "선택한 보유 목표와 대상 프로그램의 자동 정리·종료 조건이 맞는지 확인하세요. 보유 시험에서 0이 항상 정답은 아닙니다."], [
            "같은 보유 목표와 수량으로 실행해 판정 시점 보유를 목표와 비교하세요.",
            "정리까지 확인할 때는 별도 정상 왕복으로 실행하고 보유 시험의 판정을 바꾸지 않은 채 비교하세요."]),
}


def _event_id(event: dict) -> str:
    return str(event.get("id", event.get("event_id", event.get("seq", ""))))


def build_next_checks(report: dict) -> list[dict]:
    """관측 근거를 첨부한 점검 질문·다음 검증안을 반환한다. 새 합격/불합격은 만들지 않는다."""
    view = _dict(report.get("run"))
    spec, assessment = _dict(view.get("spec")), _dict(view.get("assessment", report.get("assessment")))
    events = [e for e in _list(report.get("events")) if isinstance(e, dict)]
    checks = [c for c in _list(view.get("checks", assessment.get("checks"))) if isinstance(c, dict)]
    case = str(spec.get("case_id", ""))
    title, inspect, verify = CASE_GUIDANCE.get(case, (
        "시험 조건과 기록 범위 확인", ["저장된 시험 목표와 부족한 검사 근거를 확인하세요. 미지원 사례의 내부 원인을 추정하지 않습니다."],
        ["같은 입력의 정상 시험과 비교하고 조건을 하나씩 바꿔 재검증하세요."] ))
    observed = []
    known_ids = {_event_id(e) for e in events}
    for check_id in ("fault_exercised", "plan_exercised", "goal_position", "no_open_orders"):
        check = next((c for c in checks if c.get("id") == check_id), None)
        if check:
            refs = check.get("evidence_ids", check.get("evidence", []))
            observed.append({"text": f'저장된 검사 「{check.get("title", check_id)}」: {check.get("verdict", check.get("status", "미기록"))}. {check.get("message", "")}',
                             "event_ids": [str(ref) for ref in _list(refs) if str(ref) in known_ids]})
    verdict = view.get("verdict", assessment.get("verdict"))
    if verdict in {"NOT_EXERCISED", "PENDING", "INCONCLUSIVE", "ERROR", "UNSUPPORTED"}:
        # 미발동 시험을 원인 분석처럼 설명하지 않는다. 먼저 시험 경로의 실행을 안내한다.
        return [{"title": "먼저 시험 실행 범위를 확인하세요", "observed": observed,
                 "inspect": ["시험 미실행·관찰 중·자료 부족은 장애 대응 합격이나 원인 확정이 아닙니다. 저장된 검사 설명과 선언한 주문의 발생 여부를 확인하세요."],
                 "verify": ["연결 설정·직접 주문 실행 경로·시작 대기시간을 확인하고 같은 선언으로 시험을 완료한 후 사례별 재검증을 진행하세요."]}]
    fault_index = next((i for i, e in enumerate(events) if e.get("kind") == "fault.triggered"), -1)
    selected = select_reconciliation_events(events)
    # 장애 직후 조회와 마지막 잔고 응답을 보여준다. 전체 원문은 별도 영역에 보존한다.
    query_facts = []
    for endpoint in ("order-history", "open-interest"):
        candidates = [i for i in sorted(selected) if i > fault_index
                      and events[i].get("kind") == "http.response.attempt" and _endpoint(events[i]) == endpoint]
        indexes = list(dict.fromkeys(candidates[:2] + candidates[-1:]))
        for index in indexes:
            sentence = reconciliation_summary(events[index], spec)
            if sentence:
                query_facts.append({"text": sentence, "event_ids": [_event_id(events[index])]})
    observed.extend(query_facts)
    cards = [{"title": title, "observed": observed, "inspect": list(inspect), "verify": list(verify)}]
    failed_risk = [c for c in checks if c.get("id") in {"entry_budget", "position_bounds", "goal_position", "no_open_orders"}
                   and c.get("verdict", c.get("status")) == "FAIL"]
    if failed_risk:
        cards.append({"title": "남은 보유·중복 주문부터 확인하세요", "observed": [
            {"text": f'{c.get("title", c.get("id"))}: {c.get("message", "")}',
             "event_ids": [str(ref) for ref in _list(c.get("evidence_ids", c.get("evidence", []))) if str(ref) in known_ids]}
            for c in failed_risk],
            "inspect": ["판정 시점 보유·미체결·접수 대기와 정리 주문 중복·수량 초과를 확인하세요. 나중에 0이 돼도 판정 시점의 미충족은 별도로 남습니다."],
            "verify": ["같은 장애에서 정리 요청 반복·부분 체결·늦은 체결을 나눠 재검증하세요. 미지원 조건은 추가 시험으로 설계해야 합니다."]})
    return cards
