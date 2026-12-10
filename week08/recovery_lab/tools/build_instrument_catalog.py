"""로컬 NH 종목마스터에서 선택용 선물 목록을 만듭니다. 외부 서버는 호출하지 않습니다."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path


SCHEMA_VERSION = 1
DOMESTIC_HEADER = (
    "mrkt_tp", "fo_tp", "opt_tp", "under_name", "exp_ym", "cme_tp", "class",
    "kospi_key", "series", "rank_serie", "name_kor", "name_eng", "upper_p_lv1",
    "lower_p_lv1", "strike_p", "inst_grp_cd", "p_dec", "ctrt_size", "rem_cnt",
    "dynmc_yn", "dynmc_up_p", "dynmc_dn_p", "real_Code", "kofex_Code", "mrkt_code", "trd_code",
)
OVERSEAS_HEADER = (
    "code", "VenderCode", "ExchName", "enam", "name", "exch", "type", "sect", "pind",
    "trdf", "tsiz", "adjv", "lmon", "lmon_my", "comd", "yymm", "yymm1", "prev", "tval", "subExch",
)
SOURCE_SPECS = (
    ("국내종목마스터파일/상품선물스프레드옵션.txt", "domestic", "commodity"),
    ("국내종목마스터파일/주식선물스프레드옵션.txt", "domestic", "stock_futures"),
    ("국내종목마스터파일/지수선물_스프레드_옵션.txt", "domestic", "index"),
    ("해외종목마스터파일/CME선물스프레드.txt", "overseas", "overseas_futures"),
    ("해외종목마스터파일/기타선물.txt", "overseas", "overseas_futures"),
)
HEADER_SPECS = (
    ("국내종목마스터파일/헤더정보_국내.txt", DOMESTIC_HEADER),
    ("해외종목마스터파일/헤더정보_해외.txt", OVERSEAS_HEADER),
)
EXCHANGE_IDS = {"FCME": "01", "FERX": "04", "FSGX": "05", "FHKE": "06", "FICE": "11", "FCBO": "15"}


def _read_source(master_root: Path, relative: str) -> tuple[list[str], dict]:
    path = master_root / relative
    try:
        raw = path.read_bytes()
        # 잘못된 인코딩을 대체 문자로 감추지 않습니다. BOM 유무만 허용합니다.
        text = raw.decode("utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"{relative}: UTF-8 원본을 읽을 수 없습니다.") from exc
    lines = text.splitlines()
    metadata = {
        "path": relative,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "modified_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
        "rows": sum(bool(line.strip()) for line in lines),
        "outright_futures_rows": 0,
    }
    return lines, metadata


def _positive_decimal(value: str, location: str, field: str) -> str:
    try:
        if value != value.strip():
            raise InvalidOperation
        parsed = Decimal(value)
        if not parsed.is_finite() or parsed <= 0:
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        raise ValueError(f"{location}: {field} 값은 유한한 양수여야 합니다.") from None
    # 원본의 십진 문자열을 보관하므로 반올림하거나 승수를 유도하지 않습니다.
    return value


def _expiry(value: str, domestic: bool, location: str) -> tuple[str | None, str]:
    expected_length = 8 if domestic else 6
    if len(value) != expected_length or not value.isascii() or not value.isdigit():
        raise ValueError(f"{location}: 만기 정보 형식이 알려진 스키마와 다릅니다.")
    try:
        parsed = datetime.strptime(value, "%Y%m%d" if domestic else "%Y%m")
    except ValueError:
        raise ValueError(f"{location}: 유효하지 않은 만기 정보입니다.") from None
    if domestic:
        return parsed.date().isoformat(), "exp_ym 헤더는 만기년월이며 원본은 8자리 날짜입니다. 최종거래일로 확인되지 않았습니다."
    return None, "yymm은 만기년월만 제공합니다. 최종거래일은 알 수 없습니다."


def _required(value: str, location: str, field: str) -> str:
    if not value or value != value.strip():
        raise ValueError(f"{location}: {field} 값이 없거나 앞뒤 공백이 있습니다.")
    return value


def build_catalog(master_root: Path | str) -> dict:
    """알려진 헤더와 행 구조를 검사하고 중복 주야간 종목을 합칩니다."""
    master_root = Path(master_root)
    source_files = []
    for relative, expected in HEADER_SPECS:
        lines, metadata = _read_source(master_root, relative)
        actual = tuple(line.split("\t", 1)[0] for line in lines if line.strip())
        if actual != expected:
            raise ValueError(f"{relative}: 알려진 헤더와 다릅니다. 스키마를 먼저 확인하세요.")
        metadata["kind"] = "header"
        source_files.append(metadata)

    records: dict[str, dict] = {}
    for relative, market, category in SOURCE_SPECS:
        lines, metadata = _read_source(master_root, relative)
        metadata["kind"] = "data"
        source_files.append(metadata)
        domestic = market == "domestic"
        for row_number, line in enumerate(lines, 1):
            if not line.strip():
                continue
            # 끝의 빈 필드도 열이므로 줄 전체를 strip하거나 빈 필드를 버리지 않습니다.
            fields = line.split(";")
            location = f"{relative}:{row_number}"
            if len(fields) != (26 if domestic else 20):
                raise ValueError(f"{location}: 열 개수가 알려진 스키마와 다릅니다.")
            if domestic:
                if (fields[1], fields[2]) not in {("F", "1"), ("C", "2"), ("O", "3"), ("O", "4")}:
                    raise ValueError(f"{location}: 알려지지 않은 선물/옵션/스프레드 구분입니다.")
                if fields[1:3] != ["F", "1"]:
                    continue
                if fields[5] not in {"day", "night"}:
                    raise ValueError(f"{location}: 알려지지 않은 주야간 구분입니다.")
                symbol = _required(fields[8], location, "series")
                realtime_symbol = _required(fields[22], location, "real_Code")
                name, english_name = fields[10].strip(), fields[11].strip()
                exchange, sessions, product_code = "", [fields[5]], fields[3]
                multiplier = _positive_decimal(fields[17], location, "ctrt_size")
                tick_size, expiry_raw = None, fields[4]
            else:
                if fields[6] not in {"F", "S", "O"}:
                    raise ValueError(f"{location}: 알려지지 않은 선물/옵션/스프레드 구분입니다.")
                if fields[6] != "F":
                    continue
                symbol = _required(fields[0], location, "code")
                realtime_symbol = _required(fields[1], location, "VenderCode")
                name, english_name = fields[4].strip(), fields[3].strip()
                exchange = _required(fields[2], location, "ExchName")
                if EXCHANGE_IDS.get(exchange) != fields[5]:
                    raise ValueError(f"{location}: 거래소 코드와 ID 조합을 확인할 수 없습니다.")
                if fields[9] not in {"0", "1"}:
                    raise ValueError(f"{location}: 알려지지 않은 거래여부 값입니다.")
                sessions, product_code = [], fields[14]
                tick_size = _positive_decimal(fields[10], location, "tsiz")
                multiplier, expiry_raw = None, fields[15]
            if not name or not english_name:
                raise ValueError(f"{location}: 한글 또는 영문 종목명이 없습니다.")
            expiry_date, expiry_information = _expiry(expiry_raw, domestic, location)
            metadata["outright_futures_rows"] += 1
            record = {
                "id": f"{market}:{symbol}", "market": market, "symbol": symbol,
                "name": name, "english_name": english_name, "exchange": exchange,
                "sessions": sessions, "category": category, "product_code": product_code,
                "tick_size": tick_size, "multiplier": multiplier,
                "expiry_raw": expiry_raw, "expiry_date": expiry_date, "expiry_information": expiry_information,
                "realtime_symbol": realtime_symbol,
                "sources": [{"path": relative, "row": row_number}],
                "apply_values": {"symbol": symbol, "name": name, "market": market, "exchange": exchange},
            }
            for field in ("tick_size", "multiplier"):
                if record[field] is not None:
                    record["apply_values"][field] = record[field]
            previous = records.get(record["id"])
            if previous is not None:
                # 주야간 차이만 합칩니다. 서로 다른 계약을 같은 코드로 덮어쓰지 않습니다.
                identity = set(record) - {"sources", "sessions"}
                if any(previous.get(key) != record[key] for key in identity) or not domestic or set(previous["sessions"]) & set(sessions):
                    raise ValueError(f"{location}: 같은 종목 코드의 중복 정보가 충돌합니다.")
                previous["sessions"] = sorted(set(previous["sessions"] + sessions))
                previous["sources"].extend(record["sources"])
            else:
                records[record["id"]] = record

    items = sorted(records.values(), key=lambda item: (item["market"], item["exchange"], item["symbol"]))
    domestic_count = sum(item["market"] == "domestic" for item in items)
    return {
        "schema_version": SCHEMA_VERSION,
        "snapshot": {
            "as_of": None, "status": "historical_local_snapshot", "is_live": False,
            "description": "사용자가 제공한 NH 로컬 마스터의 일반 선물 선택용 목록",
            "counts": {"domestic": domestic_count, "overseas": len(items) - domestic_count, "total": len(items)},
            "source_files": source_files,
            "encoding": "utf-8", "delimiter": ";",
            "field_provenance": {
                "domestic": {"header_path": HEADER_SPECS[0][0], "symbol": "series", "realtime_symbol": "real_Code",
                             "name": "name_kor", "english_name": "name_eng", "exchange": None,
                             "tick_size": None, "multiplier": "ctrt_size", "expiry_raw": "exp_ym"},
                "overseas": {"header_path": HEADER_SPECS[1][0], "symbol": "code", "realtime_symbol": "VenderCode",
                             "name": "name", "english_name": "enam", "exchange": "ExchName",
                             "tick_size": "tsiz", "multiplier": None, "expiry_raw": "yymm"},
            },
            "limitations": [
                "과거 로컬 파일의 참고 목록입니다. 파일 수정시각은 기준일이나 현재 거래 가능 여부를 증명하지 않습니다.",
                "국내 일반 선물(F/1)과 해외 일반 선물(F)만 포함합니다. 스프레드, 옵션, 현물 주식은 포함하지 않습니다.",
                "주야간 중복 종목은 하나로 합치며 수동 종목 등록을 제한하지 않습니다.",
                "국내 틱 단위와 해외 거래승수는 원본에 직접 제공되지 않아 비워 둡니다. 소수점 자리수나 틱 가치를 변환하지 않습니다.",
                "최종거래일, 현재가, 매수·매도 호가, 주문가능수량, 초기 보유는 자동 입력하지 않습니다.",
                "해외 exchange는 원본 요청용 코드입니다. 예를 들어 FHKE를 화면 표기인 HKEX로 바꾸지 않습니다.",
            ],
        },
        "items": items,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--master-root", required=True, type=Path, help="두 종목마스터 폴더가 들어 있는 상위 폴더")
    parser.add_argument("--output", required=True, type=Path, help="생성할 선택용 JSON 파일")
    args = parser.parse_args()
    try:
        catalog = build_catalog(args.master_root)
    except ValueError as exc:
        parser.exit(2, f"종목 목록 생성 실패: {exc}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(catalog["snapshot"]["counts"], ensure_ascii=False))


if __name__ == "__main__":
    main()
