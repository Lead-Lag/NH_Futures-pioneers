"""보고서가 '현재 0'으로 마감 시점의 실패를 가리지 않는지 검사한다.

사용자 프로그램이나 NH 서버를 호출하지 않는다. 아래 값은 수동으로 정한
서로 다른 두 시점의 기대값이며, 보고서가 판정을 다시 계산하면 안 된다.
"""
import json

from backend.app.reports import build_report, export_report, render_html


def report_fixture():
    view = {
        "id": "report-only-fixture", "state": "FINISHED", "verdict": "FAIL",
        "resolved_hash": "fixture-hash", "cutoff_seq": 2,
        "spec": {"title": "<script>시험</script>", "case_id": "history_visibility_delayed"},
        "ledger": {"positions": {"foreign::USER-SYMBOL": 0}, "orders": []},
        "checks": [{"id": "goal_position", "title": "목표", "verdict": "FAIL",
                    "message": "마감 당시 1계약", "evidence_ids": ["r:2"]}],
        "assessment": {"positions_at_deadline": {"foreign::USER-SYMBOL": 1},
                       "target_positions": {"foreign::USER-SYMBOL": 0},
                       "open_orders_at_deadline": 0, "observation_complete": True,
                       "outcome": {"position_result": "unresolved", "internal_state": "unverified"}},
        "observability": {"internal_order_block": "unverified", "client_receipt": "unknown"},
        "execution_manifest": {"git": {"commit": None, "reason": "not a Git checkout"},
                               "source_sha256": {"domain.py": "test-digest"},
                               "target_command": {"value": None, "source": "not_observed"}},
    }
    events = [{"id": f"r:{i}", "seq": i, "at": "2031-01-01T09:00:00+09:00",
               "kind": "fixture", "data": {"text": "<script>사건</script>"}} for i in (1, 2, 3)]
    return view, events


def test_report_keeps_deadline_failure_current_cleanup_and_unknown_internal_state(tmp_path):
    view, events = report_fixture()
    report = build_report(view, events)
    assert report["schema_version"] == 2
    assert report["run"]["verdict"] == "FAIL"
    assert report["assessment"]["positions_at_deadline"]["foreign::USER-SYMBOL"] == 1
    assert report["run"]["ledger"]["positions"]["foreign::USER-SYMBOL"] == 0
    assert [item["seq"] for item in report["events"]] == [1, 2]
    assert [item["seq"] for item in report["post_cutoff_events"]] == [3]
    assert report["observability"]["internal_order_block"] == "unverified"
    assert report["execution_manifest"]["target_command"]["source"] == "not_observed"
    export_report(tmp_path, report)
    stored = json.loads((tmp_path / "assessment.json").read_text(encoding="utf-8"))
    assert stored["positions_at_deadline"] != view["ledger"]["positions"]
    assert (tmp_path / "execution_manifest.json").exists()


def test_report_html_escapes_declared_names_and_events_without_hiding_outcome():
    view, events = report_fixture()
    rendered = render_html(build_report(view, events))
    assert "<script>" not in rendered
    assert "&lt;script&gt;" in rendered
    assert "unverified" in rendered
    assert "목표·판정 시점·현재 포지션 비교" in rendered
    assert "마감 후 정리는 이전 실패를 지우지 않습니다" in rendered
