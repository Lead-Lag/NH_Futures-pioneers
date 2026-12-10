"""입력 조건과 관측 결과를 구분한 보고서를 만듭니다.

HTML은 브라우저에서 읽거나 인쇄할 수 있습니다. 사용자 프로그램의
'성공' 메시지 자체를 판정 근거로 사용하지 않습니다.
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from .store import json_text


def build_report(view: dict, events: list[dict]) -> dict:
    cutoff = view.get("cutoff_seq")
    observed = [event for event in events if cutoff is None or event["seq"] <= cutoff]
    later = [event for event in events if cutoff is not None and event["seq"] > cutoff]
    return {
        "schema_version": 2,
        "purpose": "선택한 명세에 대한 로컬 NH 주문 장애 시험",
        "run": view,
        "events": observed,
        "post_cutoff_events": later,
        "observation_cutoff_seq": cutoff,
        # 판정과 포지션 처리 결과를 한 PASS/FAIL 문구로 합치지 않는다.
        # 현재 원장에는 마감 뒤 정리 결과가 들어갈 수 있어 두 시점을 함께 내보낸다.
        "assessment": view.get("assessment", {}),
        "observability": view.get("observability", {}),
        "execution_manifest": view.get("execution_manifest", {}),
        "scope": {
            "broker": "자체 시뮬레이터, 실제 NH 호출 없음",
            "user_inputs": "사용자 선언값이며 실제 상품정보·계좌정보로 검증하지 않음",
            "observations": "서버가 직접 받은 요청과 자체 원장. 응답 전송은 대상의 수신·이해를 증명하지 않음",
            "limits": [
                "내부 신규주문 차단·프로세스 종료·실전 전략 경로의 동일성을 증명하지 않음",
                "동일한 요청 필드만으로 의미상 중복 주문을 확정하지 않음",
                "실제 수익성·헤지 경제성·실제 NH 장애 원인을 판정하지 않음",
                "로컬 서버의 시계·부분체결 계획은 시험 조건이며 실제 시장 지연·유동성을 추정한 값이 아님",
                "신규 주문이 없다는 사실만으로 내부 차단 기능이나 안전한 프로세스 종료를 증명하지 않음",
            ],
        },
    }


def render_html(report: dict) -> str:
    """원래 판정·자료는 바꾸지 않고 사람이 읽는 HTML 표현만 생성합니다."""
    from .readable_report import render_readable_html

    return render_readable_html(report)


def export_report(directory: Path, report: dict) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    view = report["run"]
    (directory / "input.yaml").write_text(yaml.safe_dump(view.get("input", view["spec"]), allow_unicode=True, sort_keys=False), encoding="utf-8")
    (directory / "resolved_case.yaml").write_text(yaml.safe_dump({"resolved_hash": view["resolved_hash"], "spec": view["spec"], "execution_manifest": view.get("execution_manifest", {})}, allow_unicode=True, sort_keys=False), encoding="utf-8")
    for filename, value in (("ledger.json", view["ledger"]), ("checks.json", view["checks"]),
                            ("assessment.json", view.get("assessment", {})),
                            ("execution_manifest.json", view.get("execution_manifest", {})),
                            ("report.json", report)):
        (directory / filename).write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (directory / "events.jsonl").write_text("\n".join(json_text(e) for e in report["events"]) + "\n", encoding="utf-8")
    (directory / "report.html").write_text(render_html(report), encoding="utf-8")
