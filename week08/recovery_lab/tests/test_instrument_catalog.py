"""선물 필터, 원본 필드 경계, 과거 목록 검색과 수동 입력의 독립성을 확인합니다."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path

import pytest

from backend.app.instrument_catalog import CATALOG_PATH, load_catalog, search_catalog
from backend.app.validation import validate_input
from tools.build_instrument_catalog import HEADER_SPECS, SOURCE_SPECS, build_catalog


def domestic_row(symbol="TEST_F", session="day", kind="F", option="1"):
    return ["6", kind, option, "TEST", "20301212", session, "", "KFXFBASE", symbol,
            symbol, "사용자 시험 선물", "User Test Future", "100", "1", "0", "004",
            "2", "250000", "17", "Y", "0", "0", symbol, "BROKER_TEST", "03", "01"]


def overseas_row(symbol="TESTZ30", kind="F"):
    return [symbol, symbol, "FHKE", "User Test Overseas", "사용자 해외 시험", "06", kind,
            "30", "3", "0", "0.050000000", "0.010000", "1", "1", "TEST", "203012",
            "", "10", "5.000000", ""]


def write_rows(path, rows):
    path.write_text("\n".join(";".join(row) for row in rows) + ("\n" if rows else ""), encoding="utf-8")


@pytest.fixture
def masters(tmp_path):
    for relative, header in HEADER_SPECS:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(field + "\t설명" for field in header) + "\n", encoding="utf-8")
    for relative, _, _ in SOURCE_SPECS:
        write_rows(tmp_path / relative, [])
    write_rows(tmp_path / SOURCE_SPECS[0][0], [
        domestic_row(), domestic_row(session="night"),
        domestic_row("SPREAD", kind="C", option="2"), domestic_row("OPTION", kind="O", option="3"),
    ])
    write_rows(tmp_path / SOURCE_SPECS[3][0], [overseas_row(), overseas_row("SPREAD", kind="S")])
    return tmp_path


def test_builder_filters_plain_futures_and_merges_sessions_without_guessing(masters):
    catalog = build_catalog(masters)
    assert catalog == build_catalog(masters)
    assert catalog["snapshot"]["counts"] == {"domestic": 1, "overseas": 1, "total": 2}
    domestic, overseas = catalog["items"]
    assert domestic["sessions"] == ["day", "night"]
    assert len(domestic["sources"]) == 2
    assert domestic["symbol"] == "TEST_F"
    assert domestic["tick_size"] is None
    assert domestic["multiplier"] == "250000"
    assert domestic["expiry_date"] == "2030-12-12"
    assert "last_trade_date" not in domestic
    assert overseas["exchange"] == "FHKE"
    assert overseas["tick_size"] == "0.050000000"
    assert overseas["multiplier"] is None
    assert overseas["expiry_date"] is None
    assert "multiplier" not in overseas["apply_values"]
    assert domestic["apply_values"] == {
        "symbol": "TEST_F", "name": "사용자 시험 선물", "market": "domestic", "exchange": "", "multiplier": "250000",
    }
    assert all("OPTION" not in item["symbol"] and "SPREAD" not in item["symbol"] for item in catalog["items"])


@pytest.mark.parametrize("change", ["width", "type", "tick", "exchange", "expiry", "session", "duplicate"])
def test_builder_rejects_unknown_or_conflicting_source_values(masters, change):
    row = overseas_row()
    relative = SOURCE_SPECS[3][0]
    rows = [row]
    if change == "width":
        row.pop()
    elif change == "type":
        row[6] = "UNKNOWN"
    elif change == "tick":
        row[10] = "NaN"
    elif change == "exchange":
        row[2] = "HKEX"
    elif change == "expiry":
        row[15] = "203013"
    elif change == "session":
        relative, row = SOURCE_SPECS[0][0], domestic_row(session="unknown")
        rows = [row]
    elif change == "duplicate":
        relative, row = SOURCE_SPECS[0][0], domestic_row()
        conflicting = domestic_row(session="night")
        conflicting[17] = "1"
        rows = [row, conflicting]
    write_rows(masters / relative, rows)
    with pytest.raises(ValueError):
        build_catalog(masters)


def test_builder_rejects_unknown_header_and_encoding(masters):
    header_path = masters / HEADER_SPECS[0][0]
    header_path.write_text("unknown\t설명\n", encoding="utf-8")
    with pytest.raises(ValueError, match="헤더"):
        build_catalog(masters)
    header_path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ValueError, match="UTF-8"):
        build_catalog(masters)


def test_builder_keeps_order_symbol_and_realtime_vendor_symbol_separate(masters):
    domestic = domestic_row()
    domestic[22] = "REALTIME_DOMESTIC"
    write_rows(masters / SOURCE_SPECS[0][0], [domestic])
    overseas = overseas_row()
    overseas[1] = "REALTIME_OVERSEAS"
    write_rows(masters / SOURCE_SPECS[3][0], [overseas])
    first, second = build_catalog(masters)["items"]
    assert first["symbol"] == first["apply_values"]["symbol"] == "TEST_F"
    assert first["realtime_symbol"] == "REALTIME_DOMESTIC"
    assert second["symbol"] == second["apply_values"]["symbol"] == "TESTZ30"
    assert second["realtime_symbol"] == "REALTIME_OVERSEAS"
    assert "realtime_symbol" not in first["apply_values"]


def test_search_matches_names_symbols_exchange_and_paginates(masters, tmp_path):
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(build_catalog(masters), ensure_ascii=False), encoding="utf-8")
    page = search_catalog(q="사용자 시험", limit=1, path=path)
    assert (page["total"], page["matched"], len(page["items"])) == (2, 2, 1)
    assert search_catalog(q="user TEST overseas", market="overseas", exchange="fhke", path=path)["matched"] == 1
    assert search_catalog(q="TEST_F", offset=1, path=path)["items"] == []
    assert search_catalog(q="", offset=1, limit=1, path=path)["items"][0]["market"] == "overseas"
    assert search_catalog(q="no such instrument", path=path)["matched"] == 0
    page["items"][0]["name"] = "변경"
    page["snapshot"]["as_of"] = "변경"
    assert search_catalog(path=path)["items"][0]["name"] == "사용자 시험 선물"
    assert load_catalog(path)["snapshot"]["as_of"] is None


@pytest.mark.parametrize("kwargs", [{"limit": 0}, {"limit": 101}, {"limit": True}, {"offset": -1},
                                      {"offset": 1.5}, {"market": "stock"}, {"q": None}])
def test_search_rejects_invalid_parameters(kwargs):
    with pytest.raises(ValueError):
        search_catalog(**kwargs)


def test_packaged_snapshot_counts_provenance_and_direct_source_fields():
    catalog = load_catalog()
    assert catalog["schema_version"] == 1
    snapshot = catalog["snapshot"]
    assert snapshot["counts"] == {"domestic": 1846, "overseas": 1169, "total": 3015}
    assert snapshot["as_of"] is None and snapshot["is_live"] is False
    assert len(catalog["items"]) == len({item["id"] for item in catalog["items"]}) == 3015
    assert len(snapshot["source_files"]) == 7
    paths = {entry["path"] for entry in snapshot["source_files"]}
    for source in snapshot["source_files"]:
        assert not Path(source["path"]).is_absolute() and ":" not in source["path"]
        assert len(source["sha256"]) == 64 and source["modified_at"]
    for market in ("domestic", "overseas"):
        assert snapshot["field_provenance"][market]["header_path"] in paths
    by_id = {item["id"]: item for item in catalog["items"]}
    kospi = by_id["domestic:A016C000"]
    assert kospi["multiplier"] == "250000" and kospi["tick_size"] is None
    assert kospi["expiry_raw"] == "20261210" and kospi["expiry_date"] == "2026-12-10"
    assert kospi["sessions"] == ["day", "night"]
    australian = by_id["overseas:6AZ26"]
    assert australian["tick_size"] == "0.000050000" and australian["multiplier"] is None
    assert australian["expiry_raw"] == "202612" and australian["expiry_date"] is None
    assert by_id["overseas:HCEIX26"]["exchange"] == "FHKE"
    allowed_apply = {"symbol", "name", "market", "exchange", "tick_size", "multiplier"}
    for item in catalog["items"]:
        assert "last_trade_date" not in item
        assert set(item["apply_values"]) <= allowed_apply
        assert item["realtime_symbol"] == item["symbol"]
        for source in item["sources"]:
            assert source["path"] in paths and source["row"] > 0
        if item["market"] == "domestic":
            assert item["exchange"] == "" and item["tick_size"] is None
            assert Decimal(item["multiplier"]) > 0 and "tick_size" not in item["apply_values"]
        else:
            assert item["exchange"].startswith("F") and Decimal(item["tick_size"]) > 0
            assert item["multiplier"] is None and "multiplier" not in item["apply_values"]
        for field, value in item["apply_values"].items():
            assert item[field] == value
    assert CATALOG_PATH.exists()


def test_catalog_does_not_restrict_manual_instrument_registration():
    symbol = "USER_MANUAL_NOT_IN_CATALOG"
    assert search_catalog(q=symbol)["matched"] == 0
    raw = {
        "case_id": "normal_round_trip", "title": "목록 밖 수동 종목",
        "observation_seconds": 1, "activation_timeout_seconds": 0.15,
        "client_timeout_seconds": 0.1, "response_delay_seconds": 0.4,
        "target_intent_index": 0, "goal": "restore_initial",
        "instruments": [{"symbol": symbol, "name": "수동 입력", "tick_size": "0.5", "multiplier": "3",
                         "last": "20", "bid": "19.5", "ask": "20.5", "orderable_quantity": 10,
                         "last_trade_date": "2030-12-12", "initial_position": 0}],
        "intents": [{"symbol": symbol, "side": "BUY", "quantity": 2}],
    }
    result = validate_input(deepcopy(raw))
    assert result["valid"], result
