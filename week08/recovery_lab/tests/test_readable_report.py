"""사람용 HTML 설명이 기존 판정·근거 범위를 바꾸지 않는지 검사한다.

시장·계좌를 호출하지 않는 보고서 전용 검사다. 원문 JSON 부록 때문에
단순 문자열 검색이 잘못 통과하지 않도록 기본 화면의 표/문장을 파싱한다.
"""
from copy import deepcopy
from html.parser import HTMLParser

from backend.app.readable_report import render_readable_html


class VisibleReport(HTMLParser):
    """접힌 원문·CSS를 제외한 기본 설명과 표를 읽는다."""

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.details = self.style = self.pre = 0
        self.tables, self.words = [], []
        self.table = self.row = self.cell = None
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        if tag == "details":
            self.details += 1
        if tag in {"style", "script"}:
            self.style += 1
        if tag == "pre":
            self.pre += 1
        if self.details or self.style or self.pre:
            return
        if tag == "table":
            self.table = []
        elif tag == "tr" and self.table is not None:
            self.row = []
        elif tag in {"td", "th"} and self.row is not None:
            self.cell = []

    def handle_endtag(self, tag):
        hidden = self.details or self.style or self.pre
        if not hidden:
            if tag in {"td", "th"} and self.cell is not None:
                self.row.append(" ".join(" ".join(self.cell).split()))
                self.cell = None
            elif tag == "tr" and self.row is not None:
                self.table.append(self.row)
                self.row = None
            elif tag == "table" and self.table is not None:
                self.tables.append(self.table)
                self.table = None
        if tag == "details":
            self.details -= 1
        if tag in {"style", "script"}:
            self.style -= 1
        if tag == "pre":
            self.pre -= 1

    def handle_data(self, data):
        if self.details or self.style or self.pre:
            return
        self.words.append(data)
        if self.cell is not None:
            self.cell.append(data)

    @property
    def text(self):
        return " ".join(" ".join(self.words).split())


def fill(seq, symbol="ALPHA", side="SELL", quantity=1, account="desk", owner="target", **order_extra):
    order = {"id": f"O{seq}", "symbol": symbol, "account_id": account,
             "instrument_key": f"{account}::{symbol}", "market": "domestic",
             "side": side, "quantity": quantity, "filled": quantity, "cancelled": 0,
             "status": "FILLED", "avg_price": "199000", "owner": owner,
             "accepted_at": "2031-01-01T00:00:01+00:00", **order_extra}
    return {"id": f"sample:{seq}", "run_id": "sample", "seq": seq,
            "at": "2031-01-01T00:00:01+00:00", "kind": "order.filled", "origin": "simulated",
            "data": {"order_id": order["id"], "order": order,
                     "execution": {"id": f"E{seq}", "quantity": quantity, "price": "199000"}}}


def fixture(case="history_visibility_delayed", verdict="FAIL", evidence=None):
    instruments = [{"account_id": "desk", "symbol": symbol, "name": name,
                    "initial_position": 0, "market": "domestic"}
                   for symbol, name in (("ALPHA", "가상 종목 A"), ("BETA", "가상 종목 B"))]
    spec = {"title": "임의 프로그램 보고서", "case_id": case, "instruments": instruments,
            "goal": "restore_initial", "observation_seconds": 30, "target_intent_index": 0,
            "fault_options": {}, "intents": [
                {"account_id": "desk", "symbol": "ALPHA", "side": "SELL", "quantity": 1},
                {"account_id": "desk", "symbol": "BETA", "side": "BUY", "quantity": 1}]}
    checks = [{"id": "plan_exercised", "title": "선언한 시험 경로 실행", "verdict": verdict,
               "message": "서버가 저장한 판정 설명", "evidence_ids": ["sample:43"] if evidence is None else evidence}]
    assessment = {"observation_complete": verdict not in {"PENDING", "NOT_EXERCISED"},
                  "positions_at_deadline": {"desk::ALPHA": 0, "desk::BETA": 0},
                  "target_positions": {"desk::ALPHA": 0, "desk::BETA": 0},
                  "open_orders_at_deadline": 0,
                  "outcome": {"position_result": "restored_initial", "internal_state": "unverified"}}
    events = [fill(43), fill(72, side="BUY")]
    view = {"id": "sample", "state": "FINISHED", "verdict": verdict, "spec": spec,
            "checks": checks, "assessment": assessment, "fault": {"triggered": True, "kind": case},
            "ledger": {"positions": {"desk::ALPHA": 0, "desk::BETA": 0},
                       "orders": [deepcopy(event["data"]["order"]) for event in events]},
            "observability": {"facts": [], "unverified": [{"title": "내부 신규 주문 차단", "status": "unverified"}]}}
    return {"schema_version": 2, "run": view, "assessment": assessment,
            "events": events, "post_cutoff_events": [], "scope": {"limits": ["내부 동작은 미확인"]}}


def plan_rows(report):
    """원문 부록과 주문 표가 아니라 계획 비교 표의 실제 수량을 읽는다."""
    parsed = VisibleReport(render_readable_html(report))
    table = next(table for table in parsed.tables
                 if table and any("필요 체결" in cell for cell in table[0])
                 and any("실제 체결" in cell for cell in table[0]))
    required = next(i for i, cell in enumerate(table[0]) if "필요 체결" in cell)
    actual = next(i for i, cell in enumerate(table[0]) if "실제 체결" in cell)
    return parsed, {" ".join(row): (row[required], row[actual]) for row in table[1:]}


def test_human_report_explains_successful_first_fill_and_missing_second_entry():
    report = fixture()
    parsed, rows = plan_rows(report)
    alpha = next(counts for name, counts in rows.items() if "ALPHA" in name)
    beta = next(counts for name, counts in rows.items() if "BETA" in name)
    assert "1" in alpha[0] and "1" in alpha[1]
    assert "1" in beta[0] and "0" in beta[1]
    assert "누락" in parsed.text or "부족" in parsed.text or "미완료" in parsed.text
    assert "FAIL" in parsed.text


def test_plan_counts_do_not_use_cleanup_current_ledger_or_later_fills():
    report = fixture()
    report["events"] += [fill(80, symbol="BETA", side="BUY")]
    report["post_cutoff_events"] = [fill(90, symbol="BETA", side="BUY")]
    report["run"]["ledger"]["orders"].append(fill(80, symbol="BETA", side="BUY")["data"]["order"])
    _, rows = plan_rows(report)
    beta = next(counts for name, counts in rows.items() if "BETA" in name)
    assert "0" in beta[1]


def test_partial_fills_use_execution_delta_and_account_side_not_cumulative_quantity():
    report = fixture(evidence=["sample:43", "sample:44", "sample:45", "sample:46"])
    report["run"]["spec"]["intents"][0]["quantity"] = 3
    report["events"] = [fill(43, filled=99), fill(44, filled=99),
                        fill(45, account="another"), fill(46, side="BUY")]
    _, rows = plan_rows(report)
    alpha = next(counts for name, counts in rows.items() if "ALPHA" in name)
    assert "3" in alpha[0] and "2" in alpha[1]


def test_missing_evidence_is_unknown_not_zero():
    report = fixture(evidence=["sample:999"])
    parsed = VisibleReport(render_readable_html(report))
    assert any(word in parsed.text for word in ("불러", "미제공", "확인할 수 없", "미확인"))


def test_not_exercised_and_pending_do_not_label_absence_as_failed_entry():
    for verdict in ("NOT_EXERCISED", "PENDING"):
        report = fixture(verdict=verdict, evidence=[])
        parsed = VisibleReport(render_readable_html(report))
        assert "진입 누락" not in parsed.text
        assert "진입 실패" not in parsed.text
        assert verdict in parsed.text


def test_request_loss_does_not_require_the_declared_two_entries_to_fill():
    report = fixture(case="request_lost_before_acceptance", verdict="PASS", evidence=["sample:10"])
    report["events"] = [{"id": "sample:10", "run_id": "sample", "seq": 10,
                          "at": "2031-01-01T00:00:01+00:00", "kind": "request.not_committed",
                          "origin": "injected", "data": {"reason": "injected_before_acceptance"}}]
    report["run"]["ledger"]["orders"] = []
    parsed = VisibleReport(render_readable_html(report))
    assert "PASS" in parsed.text
    assert "진입 누락" not in parsed.text
    assert "전량" in parsed.text or "접수 전" in parsed.text


def test_html_does_not_mutate_report_and_escapes_all_user_content():
    report = fixture()
    report["run"]["spec"]["title"] = "<script>alert(1)</script>"
    report["run"]["spec"]["instruments"][0]["name"] = '<img src=x onerror="alert(2)">'
    report["events"][0]["data"]["untrusted"] = "<script>event</script>"
    before = deepcopy(report)
    result = render_readable_html(report)
    assert report == before
    assert "<script>" not in result
    assert "<img src=x" not in result
    assert "&lt;script&gt;" in result
    assert "unverified" in result


def test_report_keeps_deadline_position_separate_from_later_current_cleanup():
    report = fixture()
    report["run"]["assessment"]["positions_at_deadline"]["desk::ALPHA"] = -1
    parsed = VisibleReport(render_readable_html(report))
    assert "FAIL" in parsed.text
    assert "마감" in parsed.text and "현재" in parsed.text
    assert "마감 후 정리는 이전 실패를 지우지 않습니다" in parsed.text


def test_timeline_displays_kst_and_keeps_modified_display_time_distinct():
    report = fixture(case="timestamp_boundary")
    report["run"]["spec"]["fault_options"] = {"timestamp_offset_seconds": -1, "timestamp_precision": "seconds"}
    report["events"][0]["data"]["order"]["display_created_at"] = "2031-01-01T00:00:00+00:00"
    rendered = render_readable_html(report)
    parsed = VisibleReport(rendered)
    assert "09:00:01" in parsed.text
    assert "09:00:00" in parsed.text
    assert "표시" in parsed.text and "접수" in parsed.text


def test_rejected_leg_is_not_marked_as_missing_required_fill():
    report = fixture(case="second_leg_rejected_restore", verdict="PASS", evidence=["sample:43", "sample:44"])
    report["run"]["spec"]["reject_intent_index"] = 1
    report["events"] = [fill(43), {"id": "sample:44", "run_id": "sample", "seq": 44,
        "at": "2031-01-01T00:00:02+00:00", "kind": "order.rejected",
        "data": {"code": "SECOND_LEG_REJECTED"}}]
    parsed, rows = plan_rows(report)
    beta = next(counts for name, counts in rows.items() if "BETA" in name)
    assert "요구 없음" in beta[0]
    assert "지정 거절 대상" in parsed.text
    assert "진입 누락" not in parsed.text


def test_old_sparse_report_and_missing_http_status_remain_readable():
    report = {"run": {"id": "legacy", "verdict": "FAIL", "spec": {}, "ledger": {}, "checks": []},
        "events": [{"seq": 1, "kind": "http.response.attempt", "data": {"status_code": None}}]}
    before = deepcopy(report)
    rendered = render_readable_html(report)
    assert "FAIL" in VisibleReport(rendered).text
    assert report == before
