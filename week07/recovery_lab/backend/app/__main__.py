"""PowerShell: python -m backend.app --port 8800"""
from __future__ import annotations

import argparse
import sys

import uvicorn


def main() -> None:
    # Windows의 기본 cp949 콘솔에서도 상태 문구가 인코딩 오류로 종료되지 않게 합니다.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="LeadLag 로컬 NH 주문 장애 시험 서버")
    parser.add_argument("--host", choices=["127.0.0.1", "localhost"], default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8800)
    args = parser.parse_args()
    print(f"LeadLag: http://{args.host}:{args.port} — 실제 NH 계정·주문을 사용하지 않습니다.")
    uvicorn.run("backend.app.main:create_app", factory=True, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
