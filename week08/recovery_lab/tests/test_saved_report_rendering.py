"""기존 보고서 표현 갱신이 과거 판정·원본 파일을 변경하지 않는지 검사합니다."""
import json

import pytest

from tools.render_saved_reports import rebuild_html_reports


def saved_report(tmp_path, name="run-one"):
    folder = tmp_path / name
    folder.mkdir()
    report = {"run": {"id": name, "state": "FINISHED", "verdict": "FAIL",
        "spec": {"title": "저장된 실험", "case_id": "normal_round_trip", "instruments": [], "intents": []},
        "checks": [], "ledger": {"positions": {}, "orders": []},
        "assessment": {"message": "기존 실패 판정"}}, "events": [], "scope": {}}
    (folder / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=3) + "\n", encoding="utf-8")
    (folder / "report.html").write_text("previous html", encoding="utf-8")
    for file in ("assessment.json", "input.yaml", "events.jsonl", "execution_manifest.json"):
        (folder / file).write_text("원본 파일 " + file, encoding="utf-8")
    return folder


def test_refresh_changes_only_html_and_keeps_original_json_bytes_and_verdict(tmp_path):
    folder = saved_report(tmp_path)
    before = {p.name: p.read_bytes() for p in folder.iterdir() if p.suffix != ".html"}
    rows = rebuild_html_reports(tmp_path)
    assert rows[0]["verdict"] == "FAIL"
    assert rows[0]["json_unchanged"] is True
    assert rows[0]["action"] == "html_updated"
    assert {p.name: p.read_bytes() for p in folder.iterdir() if p.suffix != ".html"} == before
    assert (folder / "report.html").read_text(encoding="utf-8") != "previous html"
    assert not list(folder.glob("*.tmp"))


def test_dry_run_renders_without_replacing_existing_html(tmp_path):
    folder = saved_report(tmp_path)
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    rows = rebuild_html_reports(tmp_path, dry_run=True)
    assert rows[0]["action"] == "preview"
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before


def test_invalid_second_report_does_not_partially_replace_first_html(tmp_path):
    folder = saved_report(tmp_path, "a-valid")
    invalid = tmp_path / "z-invalid"
    invalid.mkdir()
    (invalid / "report.json").write_text('{"not_a_report": true}', encoding="utf-8")
    with pytest.raises(ValueError, match="실험 보고서 형식"):
        rebuild_html_reports(tmp_path)
    assert (folder / "report.html").read_text(encoding="utf-8") == "previous html"
