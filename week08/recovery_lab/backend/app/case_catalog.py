"""종목 사실을 포함하지 않는 버전 관리 시나리오 목록.

가격, 만기, 잔고 등은 전부 실행 입력에서 받는다. 이 파일과 YAML에는
장애의 종류와 판정 규칙만 두어 예전 주차의 종목이 섞이지 않게 한다.
"""

from copy import deepcopy
from pathlib import Path

import yaml


CASE_DIRECTORY = Path(__file__).resolve().parents[2] / "cases"
CASE_IDS = (
    "normal_round_trip",
    "normal_hold",
    "accepted_response_lost",
    "cancel_fill_race",
    "second_leg_rejected_restore",
    "ambiguous_order_candidates",
    "history_visibility_delayed",
    "acceptance_delayed",
    "request_lost_before_acceptance",
    "timestamp_boundary",
)


def load_case(case_id: str) -> dict:
    """허용 목록을 먼저 확인하므로 입력으로 경로를 탈출할 수 없다."""
    if case_id not in CASE_IDS:
        raise ValueError(f"지원하지 않는 케이스입니다: {case_id}")
    with (CASE_DIRECTORY / f"{case_id}.yaml").open(encoding="utf-8") as stream:
        case = yaml.safe_load(stream)
    if not isinstance(case, dict) or case.get("id") != case_id or case.get("schema_version") != 1:
        raise ValueError(f"케이스 파일 형식이 올바르지 않습니다: {case_id}")
    return deepcopy(case)


def list_cases() -> list[dict]:
    """화면과 API가 함께 사용하는, 가격 정보 없는 케이스 카탈로그."""
    return [load_case(case_id) for case_id in CASE_IDS]
