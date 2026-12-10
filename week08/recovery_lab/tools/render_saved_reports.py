r"""기존 JSON 보고서에서 HTML만 다시 만듭니다. 시험을 실행하거나 재판정하지 않습니다.

PowerShell (recovery_lab 폴더):
    .\.venv\Scripts\python.exe -X utf8 .\tools\render_saved_reports.py --dry-run
    .\.venv\Scripts\python.exe -X utf8 .\tools\render_saved_reports.py

export_report()는 JSON·설정·사건까지 내보내므로 여기서는 호출하지 않습니다.
이 도구가 쓰는 파일은 각 report.json 옆의 report.html뿐입니다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.reports import render_html


def rebuild_html_reports(results_dir: Path, *, dry_run: bool = False) -> list[dict]:
    """저장된 report.json을 읽어 표현만 갱신하고 원본 해시를 확인합니다.

    먼저 모든 입력을 읽고 HTML을 만들므로, 손상된 JSON을 발견한 상태에서
    일부 보고서부터 덮어쓰지 않습니다. 원본 자료나 SQLite는 열어 쓰지 않습니다.
    """
    directory = Path(results_dir).resolve(strict=True)
    if not directory.is_dir():
        raise ValueError("결과 폴더를 지정해 주세요.")
    prepared = []
    for source in sorted(directory.rglob("report.json")):
        # 결과 폴더 안의 연결 파일이 밖을 가리키면 그 대상은 갱신하지 않습니다.
        source.resolve().relative_to(directory)
        target = source.with_name("report.html")
        if target.exists():
            target.resolve().relative_to(directory)
        raw = source.read_bytes()
        report = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(report, dict) or not isinstance(report.get("run"), dict) or not report["run"].get("id"):
            raise ValueError(f"실험 보고서 형식이 아닙니다: {source}")
        prepared.append((source, target, raw, render_html(report), report["run"].get("verdict")))

    receipt = []
    for source, target, raw, rendered, verdict in prepared:
        if source.read_bytes() != raw:
            raise RuntimeError(f"갱신 중 원본 JSON이 변경됐습니다: {source}")
        if not dry_run:
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".tmp", prefix="report-html-", dir=target.parent, delete=False) as stream:
                    temporary = Path(stream.name)
                    stream.write(rendered)
                os.replace(temporary, target)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        if source.read_bytes() != raw:
            raise RuntimeError(f"원본 JSON 해시 확인에 실패했습니다: {source}")
        receipt.append({"report": str(source), "html": str(target), "verdict": verdict,
                        "json_sha256": hashlib.sha256(raw).hexdigest(), "json_unchanged": True,
                        "action": "preview" if dry_run else "html_updated"})
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description="원본 판정과 JSON을 유지하며 HTML 보고서만 다시 생성합니다.")
    parser.add_argument("--results-dir", type=Path, default=ROOT / "results")
    parser.add_argument("--dry-run", action="store_true", help="입력을 검토하되 HTML을 쓰지 않음")
    args = parser.parse_args()
    rows = rebuild_html_reports(args.results_dir, dry_run=args.dry_run)
    print(json.dumps({"reports": rows, "count": len(rows)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
