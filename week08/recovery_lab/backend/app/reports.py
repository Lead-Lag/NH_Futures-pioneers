"""입력 조건과 관측 결과를 구분한 보고서를 만듭니다.

HTML은 브라우저에서 읽거나 인쇄할 수 있습니다. 사용자 프로그램의
'성공' 메시지 자체를 판정 근거로 사용하지 않습니다.
"""
from __future__ import annotations

import html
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
    """모든 입력 문자열을 이스케이프해 종목명 등에 HTML이 들어가도 실행하지 않습니다."""
    view = report["run"]
    esc = lambda value: html.escape(str(value))
    rows = "".join(
        f"<tr><td>{esc(c.get('title', c.get('id', '')))}</td>"
        f"<td>{esc(c.get('verdict', ''))}</td><td>{esc(c.get('message', ''))}</td>"
        f"<td>{esc(', '.join(map(str, c.get('evidence_ids', []))))}</td></tr>"
        for c in view.get("checks", [])
    )
    event_rows = "".join(
        f"<tr><td>{esc(e['seq'])}</td><td>{esc(e['at'])}</td><td>{esc(e['kind'])}</td>"
        f"<td><pre>{esc(json_text(e['data']))}</pre></td></tr>" for e in report["events"]
    )
    assessment = view.get("assessment", {})
    comparison = {
        "target_positions": assessment.get("target_positions"),
        "positions_at_assessment_cutoff": assessment.get("positions_at_deadline"),
        "current_positions": view.get("ledger", {}).get("positions"),
        "open_orders_at_assessment_cutoff": assessment.get("open_orders_at_deadline"),
        "observation_complete": assessment.get("observation_complete"),
    }
    as_json = lambda value: esc(json.dumps(value, ensure_ascii=False, indent=2, default=str))
    return f"""<!doctype html><html lang="ko"><meta charset="utf-8">
<title>LeadLag 시험 보고서 {esc(view['id'])}</title>
<style>body{{max-width:1180px;margin:40px auto;padding:0 24px;font:15px/1.65 system-ui;color:#15392f}}
table{{border-collapse:collapse;width:100%;margin:20px 0}}td,th{{border:1px solid #cbd8d2;padding:9px;text-align:left;vertical-align:top}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#f2f6f3;padding:12px}}small{{color:#52685f}}</style>
<h1>LeadLag 주문 장애 시험</h1><p>{esc(view.get('spec', {}).get('title', ''))}</p>
<p>실행번호: {esc(view['id'])} · 상태: {esc(view['state'])} · 판정: <b>{esc(view.get('verdict',''))}</b></p>
<p><small>실제 NH 주문을 보내지 않은 로컬 시험입니다. 사용자 입력·시험 규칙·관측 결과를 구분해 읽어 주세요.</small></p>
<h2>처리 결과 — 시험 판정과 별개</h2><pre>{as_json(assessment.get('outcome', {}))}</pre>
<h2>목표·판정 시점·현재 포지션 비교</h2>
<p>관찰 중에는 현재까지의 판정 경계이며, 관찰 완료 후에는 마감 당시 값입니다. 마감 후 정리는 이전 실패를 지우지 않습니다.</p>
<pre>{as_json(comparison)}</pre>
<h2>관측한 사실과 확인하지 못한 내부 동작</h2><pre>{as_json(view.get('observability', {}))}</pre>
<h2>검사 결과</h2><table><tr><th>검사</th><th>판정</th><th>설명</th><th>근거 사건</th></tr>{rows}</table>
<h2>적용 명세 — 사용자 선언과 사례 규칙</h2><pre>{esc(json.dumps(view.get('spec', {}), ensure_ascii=False, indent=2))}</pre>
<h2>최종 시뮬레이터 원장</h2><pre>{esc(json.dumps(view.get('ledger', {}), ensure_ascii=False, indent=2))}</pre>
<h2>판정 범위</h2><pre>{esc(json.dumps(report['scope'], ensure_ascii=False, indent=2))}</pre>
<h2>실행 환경·소스 식별</h2><pre>{as_json(view.get('execution_manifest', {}))}</pre>
<h2>사건 시간표</h2><table><tr><th>순서</th><th>KST 기록 시각</th><th>종류</th><th>내용</th></tr>{event_rows}</table>
<p>관측 마감 이후 별도 통신 기록: {len(report.get('post_cutoff_events', []))}건. 확정 판정에는 사용하지 않습니다.</p>
</html>"""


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
