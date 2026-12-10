"""조회·응답 설명과 다음 확인 안내의 근거·표시 범위를 검증한다.

실제 계좌·NH 서버를 호출하지 않는다. 원문 부록의 문자열이 테스트를
잘못 통과시키지 않도록 기본 화면의 지정 섹션만 따로 읽는다.
"""
from copy import deepcopy
from html.parser import HTMLParser

from backend.app.readable_report import render_readable_html
from backend.app.report_guidance import select_reconciliation_events


class SectionText(HTMLParser):
    def __init__(self, source, section):
        super().__init__(convert_charrefs=True)
        self.section = section
        self.active = False
        self.details = 0
        self.words = []
        self.links = []
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "section" and attrs.get("id") == self.section:
            self.active = True
        if not self.active:
            return
        if tag == "details":
            self.details += 1
        if tag == "a" and not self.details:
            self.links.append(attrs.get("href", ""))

    def handle_endtag(self, tag):
        if not self.active:
            return
        if tag == "details":
            self.details -= 1
        if tag == "section":
            self.active = False

    def handle_data(self, data):
        if self.active and not self.details:
            self.words.append(data)

    @property
    def text(self):
        return " ".join(" ".join(self.words).split())


def event(seq, kind, data):
    return {"id": f"example:{seq}", "run_id": "example", "seq": seq,
            "at": "2026-12-10T06:53:55.049+00:00", "kind": kind,
            "origin": "observed", "data": data}


def response(seq, endpoint, rows, *, page="", status=200, market="domestic"):
    return event(seq, "http.response.attempt", {
        "method": "POST", "path": f"/trade/v1/{market}/{endpoint}",
        "status_code": status, "account_id": "desk",
        "body": {"Occurs1": rows, "nrec": str(len(rows)), "nxt_key": page},
        "client_receipt": "unknown"})


def fixture(case="timestamp_boundary", verdict="FAIL"):
    order = {"id": "O000001", "account_id": "desk", "symbol": "ALPHA",
             "instrument_key": "desk::ALPHA", "market": "domestic", "owner": "target",
             "side": "SELL", "quantity": 1, "filled": 1, "cancelled": 0,
             "avg_price": "199000", "status": "FILLED",
             "actual_created_at": "2026-12-10T06:53:51.039+00:00",
             "accepted_at": "2026-12-10T06:53:51.041+00:00",
             "display_created_at": "2026-12-10T06:53:50.039+00:00",
             "timestamp_precision": "seconds"}
    history_row = {"occurs1_ord_no": "O000001", "occurs1_sym": "ALPHA",
                   "occurs1_trd_div": "2", "occurs1_exch_rcv_tm": "155350",
                   "occurs1_ord_qty": "1", "occurs1_exec_qty": "1",
                   "occurs1_rem_ord_qty": "0", "occurs1_ord_sts_nm": "체결"}
    events = [event(41, "http.request", {"method": "POST", "path": "/trade/v1/domestic/order", "account_id": "desk"}),
              event(43, "order.filled", {"order": order, "order_id": "O000001",
                                       "execution": {"id": "E000001", "quantity": 1, "price": "199000"}}),
              event(44, "fault.triggered", {"case_id": case}),
              event(64, "http.request", {"method": "POST", "path": "/trade/v1/domestic/order-history", "account_id": "desk"}),
              response(65, "order-history", [history_row]),
              event(66, "http.request", {"method": "POST", "path": "/trade/v1/domestic/open-interest", "account_id": "desk"}),
              response(67, "open-interest", [{"occurs1_sym": "ALPHA", "occurs1_opint_qty": "1", "occurs1_trd_div": "2"}])]
    instruments = [{"account_id": "desk", "market": "domestic", "symbol": symbol,
                    "name": name, "initial_position": 0}
                   for symbol, name in (("ALPHA", "가상 종목 A"), ("BETA", "가상 종목 B"))]
    spec = {"case_id": case, "title": "조회 근거 예시", "instruments": instruments,
            "goal": "restore_initial", "observation_seconds": 30,
            "fault_options": {"timestamp_offset_seconds": -1, "timestamp_precision": "seconds"},
            "intents": [{"account_id": "desk", "symbol": "ALPHA", "side": "SELL", "quantity": 1},
                        {"account_id": "desk", "symbol": "BETA", "side": "BUY", "quantity": 1}]}
    checks = [{"id": "plan_exercised", "title": "선언한 시험 경로 실행", "verdict": verdict,
               "message": "저장된 판정 설명", "evidence_ids": ["example:43"]}]
    assessment = {"observation_complete": True, "positions_at_deadline": {"desk::ALPHA": -1, "desk::BETA": 0},
                  "target_positions": {"desk::ALPHA": 0, "desk::BETA": 0},
                  "outcome": {"position_result": "not_restored", "internal_state": "unverified"}}
    return {"run": {"id": "example", "state": "FINISHED", "verdict": verdict,
                    "spec": spec, "checks": checks, "assessment": assessment,
                    "fault": {"triggered": True, "kind": case},
                    "ledger": {"orders": [order], "positions": {"desk::ALPHA": -1, "desk::BETA": 0}}},
            "events": events, "post_cutoff_events": [], "assessment": assessment}


def test_order_history_and_balance_success_are_visible_in_main_timeline():
    report = fixture()
    timeline = SectionText(render_readable_html(report), "timeline")
    assert "주문내역" in timeline.text
    assert "O000001" in timeline.text
    assert "잔고" in timeline.text
    assert "매도" in timeline.text
    # 사건 65와 67이 접힌 원문이 아닌 핵심 시간표에서 바로 연결돼야 한다.
    assert "#event-4" in timeline.links
    assert "#event-6" in timeline.links
    assert any(term in timeline.text for term in ("155350", "15:53:50"))


def test_empty_history_is_not_described_as_proof_no_order_was_accepted():
    report = fixture("history_visibility_delayed")
    report["events"][4] = response(65, "order-history", [])
    timeline = SectionText(render_readable_html(report), "timeline")
    assert "0" in timeline.text and "주문내역" in timeline.text
    assert "미접수로 확정" not in timeline.text
    assert "주문이 접수되지 않았습니다" not in timeline.text
    assert any(term in timeline.text for term in ("단정", "의미하지", "미확인", "확인할 수 없"))


def test_history_with_next_page_does_not_imply_complete_order_search():
    report = fixture()
    report["events"][4]["data"]["body"]["nxt_key"] = "LOCALH:100"
    timeline = SectionText(render_readable_html(report), "timeline")
    assert any(term in timeline.text for term in ("다음 쪽", "다음 페이지", "추가 페이지"))
    assert "전체 주문이 없습니다" not in timeline.text


def test_unknown_response_shape_is_not_rendered_as_empty_history():
    report = fixture()
    report["events"][4]["data"]["body"] = {"unexpected": "shape"}
    timeline = SectionText(render_readable_html(report), "timeline")
    assert "주문내역" in timeline.text
    assert any(term in timeline.text for term in ("형식", "미기록", "확인 불가", "해석", "미확인"))


def test_next_checks_link_observations_without_claiming_client_cause():
    report = fixture()
    source = render_readable_html(report)
    guidance = SectionText(source, "next-checks")
    assert "다음 확인 사항" in guidance.text
    assert "점검" in guidance.text and "검증" in guidance.text
    assert "시각" in guidance.text
    assert any(term in guidance.text for term in ("후보", "주문 식별", "주문을 찾"))
    assert any(term in guidance.text for term in ("오프셋 0", "0초", "정상"))
    assert guidance.links  # 근거 사건으로 돌아갈 수 있다.
    assert "_find_unknown" not in guidance.text
    assert "BROKEN으로 전환됐습니다" not in guidance.text
    assert "시간 필터가 원인입니다" not in guidance.text
    assert "클라이언트가 응답을 받았습니다" not in guidance.text


def test_next_checks_do_not_make_a_pass_into_a_whole_program_guarantee():
    report = fixture(verdict="PASS")
    guidance = SectionText(render_readable_html(report), "next-checks")
    assert "다음 확인 사항" in guidance.text
    assert "안전성이 입증되었습니다" not in guidance.text
    assert "모든 장애" not in guidance.text or "보장" not in guidance.text


def test_repeated_poll_selection_keeps_response_change_without_flooding_timeline():
    report = fixture()
    empty = [response(100 + index, "order-history", []) for index in range(20)]
    found = deepcopy(report["events"][4])
    found.update({"id": "example:121", "seq": 121})
    events = report["events"][:3] + empty + [found]
    selected = select_reconciliation_events(events)
    assert len(events) - 1 in selected
    assert any(index in selected for index in range(3, 23))
    assert len(selected) < len(events) - 3


def test_guidance_is_html_escaped_and_does_not_mutate_original_report():
    report = fixture()
    report["run"]["spec"]["instruments"][0]["name"] = '<script>alert("name")</script>'
    report["events"][4]["data"]["body"]["Occurs1"][0]["occurs1_ord_no"] = '<img src=x onerror="alert(1)">'
    original = deepcopy(report)
    source = render_readable_html(report)
    assert report == original
    assert '<script>alert("name")</script>' not in source
    assert '<img src=x onerror="alert(1)">' not in source
    assert "&lt;img" in source


def test_overseas_response_fields_are_explained_too():
    report = fixture()
    row = {"occurs1_ord_no": "F000001", "occurs1_sym": "ALPHA",
           "occurs1_trd_tp": "2", "occurs1_ord_rcv_tm": "155350",
           "occurs1_ord_qty": "3", "occurs1_exec_qty": "2",
           "occurs1_ord_rem_qty": "1", "occurs1_ord_sts_nm": "부분체결"}
    report["events"][4] = response(65, "order-history", [row], market="overseas")
    report["events"][6] = response(67, "open-interest", [{"occurs1_sym": "ALPHA", "occurs1_opint_qty": "2", "occurs1_trd_tp": "2"}], market="overseas")
    timeline = SectionText(render_readable_html(report), "timeline")
    assert "F000001" in timeline.text
    assert "매도" in timeline.text
    assert "2" in timeline.text


def test_response_failure_does_not_erase_the_earlier_successful_response():
    report = fixture()
    failed = response(68, "order-history", [], status=502)
    report["events"].append(failed)
    timeline = SectionText(render_readable_html(report), "timeline")
    assert "O000001" in timeline.text
    assert "502" in timeline.text
    assert "#event-4" in timeline.links and "#event-7" in timeline.links


def test_filter_changes_and_the_end_of_each_unchanged_poll_group_are_preserved():
    # 동일한 빈 응답이라도 조회 필터가 달라지면 새 근거로 드러낸다.
    events = []
    for index, filter_value in enumerate(("0", "1", "0", "0")):
        events.extend([event(index*2, "http.request", {
            "method": "POST", "path": "/trade/v1/domestic/order-history",
            "account_id": "desk", "body": {"trd_div": filter_value}}),
            response(index*2+1, "order-history", [])])
    selected = select_reconciliation_events(events)
    assert {0, 1, 2, 3, 4, 5, 6, 7} <= selected

    # A,A,B는 마지막 A를 남겨야 언제 응답이 바뀌었는지 확인할 수 있다.
    events = [response(1, "order-history", []), response(2, "order-history", []),
              response(3, "order-history", [{"occurs1_ord_no": "FOUND"}])]
    assert select_reconciliation_events(events) == {0, 1, 2}


def test_different_response_accounts_are_not_folded_into_one_poll_group():
    events = [response(i, "open-interest", []) for i in range(4)]
    events[1]["data"]["account_id"] = "other"
    selected = select_reconciliation_events(events)
    assert 1 in selected


def test_unexercised_run_guidance_does_not_diagnose_a_fault_cause():
    report = fixture(verdict="NOT_EXERCISED")
    guidance = SectionText(render_readable_html(report), "next-checks")
    assert "시험 실행 범위" in guidance.text
    assert "직접 주문" in guidance.text
    assert "시각·후보 비교" not in guidance.text
