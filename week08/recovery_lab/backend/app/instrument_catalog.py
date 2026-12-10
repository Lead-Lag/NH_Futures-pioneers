"""동봉된 과거 종목 목록을 읽는 선택 도우미입니다. 시험 등록의 허용 목록이 아닙니다."""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path


CATALOG_PATH = Path(__file__).resolve().parents[2] / "data" / "instrument_catalog.json"


@lru_cache(maxsize=4)
def _read_catalog(path: str) -> dict:
    try:
        catalog = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("동봉된 종목 목록을 읽을 수 없습니다.") from exc
    if not isinstance(catalog, dict) or catalog.get("schema_version") != 1:
        raise ValueError("지원하지 않는 종목 목록 스키마입니다.")
    if not isinstance(catalog.get("snapshot"), dict) or not isinstance(catalog.get("items"), list):
        raise ValueError("종목 목록의 구조가 올바르지 않습니다.")
    return catalog


def load_catalog(path: Path | str | None = None) -> dict:
    """호출자가 캐시 원본을 바꾸지 못하도록 독립된 사본을 제공합니다."""
    return deepcopy(_read_catalog(str(Path(path or CATALOG_PATH).resolve())))


def search_catalog(q: str = "", market: str = "", exchange: str = "", limit: int = 50,
                   offset: int = 0, *, path: Path | str | None = None) -> dict:
    """고정 파일만 검색하며 사용자가 직접 선언한 종목에는 관여하지 않습니다."""
    if not isinstance(q, str) or not isinstance(market, str) or not isinstance(exchange, str):
        raise ValueError("검색어, 시장, 거래소는 문자열이어야 합니다.")
    market = market.strip().lower()
    if market not in {"", "domestic", "overseas"}:
        raise ValueError("시장은 domestic 또는 overseas여야 합니다.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise ValueError("검색 개수는 1~100 사이의 정수여야 합니다.")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("검색 시작 위치는 0 이상의 정수여야 합니다.")
    exchange = exchange.strip().casefold()
    terms = q.casefold().split()
    catalog = _read_catalog(str(Path(path or CATALOG_PATH).resolve()))
    matches = []
    for item in catalog["items"]:
        if market and item["market"] != market:
            continue
        if exchange and item["exchange"].casefold() != exchange:
            continue
        haystack = " ".join(str(item.get(key, "")) for key in (
            "symbol", "name", "english_name", "exchange", "category", "product_code", "expiry_raw",
        )).casefold()
        if all(term in haystack for term in terms):
            matches.append(item)
    return {
        "items": deepcopy(matches[offset:offset + limit]), "total": len(catalog["items"]),
        "matched": len(matches), "offset": offset, "limit": limit,
        "snapshot": deepcopy(catalog["snapshot"]),
    }
