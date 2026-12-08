"""데모 전략 상품 확인(조회만 — 주문 없음): 국내 미국달러 선물 · SGX 원달러 선물.

데모 전략(국내 미국달러 선물 ↔ SGX 원달러 선물)을 짜기 전에 종목코드·계약 크기·호가단위·현재가·거래시간을
실제 모의서버에서 확인한다. 해외 상품 목록(product-detail)에서 원화(KRW) 관련 상품을 찾아 칸 전체를 보여 준다.

    # week08/trading_engine 에서, 국내·해외 모의 키를 이 터미널에만
    python -m tools.check_demo_products
    python -m tools.check_demo_products --domestic A756C000      # 국내 종목코드 바꾸기

결과: results/demo_products_<시각>.json (계좌번호 등은 지움) + 화면 요약
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.journal import KST, scrub  # noqa: E402
from engine.nh_domestic import NHDomesticConnection  # noqa: E402
from engine.nh_overseas import NHOverseasConnection  # noqa: E402
from shared.contract import ENV_NH_DEMO  # noqa: E402

DEMO_URL = "https://apidemo.futures.co.kr"


class DomQuote(NHDomesticConnection):
    PATHS = {**NHDomesticConnection.PATHS, "price": "/trade/v1/domestic/price"}
    MIN_GAP = {**NHDomesticConnection.MIN_GAP, "price": 0.15}


class OvsQuote(NHOverseasConnection):
    PATHS = {**NHOverseasConnection.PATHS, "price": "/trade/v1/overseas/price",
             "product-detail": "/trade/v1/overseas/product-detail",
             "market-operations": "/trade/v1/overseas/market-operations"}
    MIN_GAP = {**NHOverseasConnection.MIN_GAP, "price": 0.15, "product-detail": 0.15, "market-operations": 0.15}


def is_krw(row: dict) -> bool:
    text = " ".join(str(v) for v in row.values()).upper()
    return "KRW" in text or "KOREAN WON" in text or "원화" in text or "원달러" in text


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--domestic", default="A756C000", help="국내 미국달러 선물 종목코드 (기본 12월물 추정)")
    a = ap.parse_args()
    out: dict = {"checked_at": datetime.now(KST).isoformat(timespec="seconds")}

    dk, ds = os.getenv("NH_APP_KEY", ""), os.getenv("NH_APP_SECRET", "")
    ok_, os_ = os.getenv("NH_OVS_APP_KEY", ""), os.getenv("NH_OVS_APP_SECRET", "")
    if not (dk and ds and ok_ and os_):
        raise SystemExit("국내·해외 키 4개를 이 터미널에서 설정하세요 (NH_APP_KEY/SECRET, NH_OVS_APP_KEY/SECRET).")

    dom = DomQuote(DEMO_URL, dk, ds, env=ENV_NH_DEMO)
    try:
        out["domestic_price"] = dom._read("price", {"sym": a.domestic})
    except Exception as exc:
        out["domestic_price_error"] = str(exc)[:300]

    ovs = OvsQuote(DEMO_URL, ok_, os_, env=ENV_NH_DEMO)
    products = []
    for exch in ("SGX", "FSGX", ""):
        try:
            rows = ovs._read("product-detail", {"cur_cd": "", "exch_cd": exch, "fut_opt_div_cd": "", "nxt_key": "",
                                                "prd_cd": "", "prd_grp_cd": "", "prd_nm": "", "sett_cd": ""}).get("Occurs1") or []
        except Exception as exc:
            out.setdefault("product_detail_errors", {})[exch or "(전체)"] = str(exc)[:300]
            continue
        products = [r for r in rows if is_krw(r)]
        out["product_detail_exch"] = exch or "(전체)"
        out["product_detail_count"] = len(rows)
        if products:
            break
    out["krw_products"] = products

    prices, ops = {}, {}
    for r in products:
        prd = str(r.get("occurs1_prd_cd") or r.get("prd_cd") or "").strip()
        exch = str(r.get("occurs1_exch_cd") or r.get("exch_cd") or "SGX").strip()
        if not prd:
            continue
        try:
            ops[prd] = ovs._read("market-operations", {"fut_opt_div_cd": "", "prd_grp_cd": "", "exch_cd": "",
                                                       "cur_cd": "", "prd_cd": prd, "prd_nm": "", "nxt_key": ""})
        except Exception as exc:
            ops[prd] = {"error": str(exc)[:200]}
        for sym in (f"{prd}Z26", f"{prd}F27"):
            for ex in ("FSGX", exch):
                try:
                    prices[sym] = ovs._read("price", {"Iccurs1": [{"iccurs1_exch_cd": ex, "iccurs1_sym": sym}]})
                    prices[sym]["_exch_cd_used"] = ex
                    break
                except Exception as exc:
                    prices[sym] = {"error": str(exc)[:200]}
    out["overseas_prices"], out["market_operations"] = prices, ops

    path = ROOT / "results" / f"demo_products_{datetime.now(KST):%Y%m%d_%H%M%S}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(scrub(out), ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"저장 → {path.relative_to(ROOT)}\n")
    dp = out.get("domestic_price")
    if isinstance(dp, dict):
        flat = dp.get("Occurs1", [dp])[0] if isinstance(dp.get("Occurs1"), list) and dp.get("Occurs1") else dp
        keys = [k for k in flat if any(w in k for w in ("sym_nm", "last_pric", "lst_trd_dt", "rem_dy", "sym"))]
        print(f"[국내 {a.domestic}] " + " · ".join(f"{k}={str(flat[k]).strip()}" for k in keys[:8]))
    else:
        print(f"[국내 {a.domestic}] 실패: {out.get('domestic_price_error')}")
    print(f"\n[해외 상품 목록] 거래소 {out.get('product_detail_exch')} · 전체 {out.get('product_detail_count')}개 중 원화 관련 {len(products)}개")
    for r in products:
        short = {k.replace("occurs1_", ""): str(v).strip() for k, v in r.items() if str(v).strip()}
        print("  " + json.dumps(short, ensure_ascii=False)[:400])
    for sym, p in prices.items():
        if "error" in p:
            print(f"[해외 현재가 {sym}] 실패: {p['error'][:120]}")
        else:
            row = (p.get("Occurs1") or [p])[0]
            keys = [k for k in row if any(w in k for w in ("sym_nm", "last", "trd_dt", "pric"))][:6]
            print(f"[해외 현재가 {sym}] " + " · ".join(f"{k.replace('occurs1_', '')}={str(row[k]).strip()}" for k in keys))


if __name__ == "__main__":
    main()
