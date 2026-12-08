"""해외 모의계좌 체결 통보 실측 — 연결 규격의 「해외 체결 수량」 항목을 확인하기 위한 1회성 도구.

확인하려는 것
  1. 해외 실시간 주문/체결 통보(O1)에 어떤 칸이 오는가 (exec_qty · per_exec_qty · exec_no …)
  2. exec_qty 가 누적 체결량인가, 이번 체결량인가 (주문이 여러 번에 나눠 체결되면 판별 가능)
  3. 해외 주문내역(order-history)은 체결마다 줄이 따로 오는가, 주문당 한 줄인가
  4. 전송 → 접수 통보 → 체결 통보 → 주문내역 반영까지 걸리는 시간 (UNKNOWN 해소 규칙 재확인용)

하는 일 (모의계좌 전용, 실전 키로는 돌지 않음)
  ① 웹소켓 연결 → 세션 초기화 → O1 구독 (받은 메시지를 원본 그대로 기록)
  ② 신규 주문 1건 (기본 2계약 시장가 — 나눠 체결될 기회를 주려고 2계약)
  ③ 15초 동안 1초마다 주문내역 조회 (원본 기록)
  ④ 반대 주문으로 포지션 정리 → 다시 15초 기록
  ⑤ 잔고로 순포지션 0 확인 → 요약 출력

실행 (PowerShell, 이 폴더에서)
    python -m pip install requests websockets
    $env:NH_OVS_APP_KEY="..."; $env:NH_OVS_APP_SECRET="..."      # 해외 모의 키. 파일에 쓰지 말 것
    python fill_probe_overseas.py --sym MKUZ26                    # 종목코드는 앱에서 확인
    python fill_probe_overseas.py --sym MKUZ26 --price 1395.0     # 시장가를 안 받는 거래소면 지정가

기록: results/fill_probe_<시각>/  o1_raw.jsonl · order_calls.jsonl · order_history_raw.jsonl ·
      events.jsonl · api_calls.csv · summary.json   (키·토큰은 기록하지 않음. 계좌번호 칸은 지움)
"""
from __future__ import annotations

import argparse
import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from nh_overseas import ApiFailure, NoResponse, OverseasClient, keys_from_env

KEY_PATH = "/permission/v1/web-socket-key"
STREAM_PATH = "/trade/ws-stream"
# 기록에서 지울 칸: 계좌번호·사용자 ID·접속 IP. 해외 응답은 ac_no · action_acnt · occurs1_ac_no ·
# work_empl · occurs1_user_id · occurs1_ip_addr 로 옴(12/4 실측) — 이름 일부로 넓게 맞춘다.
PRIVATE_PARTS = ("ac_no", "acnt", "acct", "account", "user_id", "work_empl", "ip_addr", "empl")


def _private(key: str) -> bool:
    k = key.lower()
    return any(p in k for p in PRIVATE_PARTS)


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def scrub(obj: Any) -> Any:
    """계좌번호로 보이는 칸을 지운 사본."""
    if isinstance(obj, dict):
        return {k: ("<removed>" if _private(k) else scrub(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


class Recorder:
    def __init__(self, out: Path):
        out.mkdir(parents=True, exist_ok=True)
        self.out = out
        self.files: dict[str, Any] = {}
        self.lock = threading.Lock()

    def write(self, name: str, rec: dict[str, Any]) -> None:
        with self.lock:
            f = self.files.get(name) or open(self.out / name, "a", encoding="utf-8")
            self.files[name] = f
            f.write(json.dumps(scrub(rec), ensure_ascii=False, default=str) + "\n")
            f.flush()

    def event(self, kind: str, **kw: Any) -> None:
        self.write("events.jsonl", {"ts": now(), "kind": kind, **kw})
        print(f"{datetime.now():%H:%M:%S}  [{kind}] " + " ".join(f"{k}={v}" for k, v in kw.items()), flush=True)


class OrderFeed(threading.Thread):
    """해외 O1 구독. 메시지를 원본 그대로 기록만 한다(해석은 요약 단계에서)."""

    def __init__(self, api: OverseasClient, rec: Recorder):
        super().__init__(daemon=True)
        self.api, self.rec = api, rec
        self.ready = threading.Event()
        self.stop_flag = threading.Event()
        self.messages: list[dict[str, Any]] = []

    def _key(self) -> str:
        self.api._ensure_token()
        r = self.api.s.get(self.api.base + KEY_PATH, timeout=10,
                           headers={"Authorization": f"Bearer {self.api.token}"})
        key = str((r.json() or {}).get("access_key") or "").strip()
        if r.status_code >= 400 or not key:
            raise RuntimeError(f"접속키 발급 실패 HTTP {r.status_code}")
        return key

    def run(self) -> None:
        from websockets.sync.client import connect
        url = (self.api.base.replace("https://", "wss://") + STREAM_PATH
               + "?access_key=" + quote(self._key(), safe=""))
        with connect(url, open_timeout=15, close_timeout=5, ping_interval=None) as ws:
            ws.send(json.dumps({"header": {"api_ver": "1", "action": "0"},
                                "body": {"action_code": "session_init", "session_token": self.api.token}}))
            while True:
                msg = json.loads(ws.recv(timeout=15))
                if str(msg.get("code") or "").lower() == "pingpong":
                    ws.send(json.dumps(msg))
                    continue
                if msg.get("code") == "INIT" and msg.get("msg") == "INIT_SUCCESS":
                    break
                raise ConnectionError(f"세션 초기화 거절: {str(msg)[:200]}")
            ws.send(json.dumps({"header": {"api_ver": "1", "action": "A"}, "body": {"action_code": "O1"}}))
            self.rec.event("ws_connected", subscribed="O1")
            while not self.stop_flag.is_set():
                try:
                    raw = ws.recv(timeout=1)
                except TimeoutError:
                    continue
                recv = now()
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if str(msg.get("code") or "").lower() == "pingpong":
                    ws.send(json.dumps(msg))
                    continue
                if msg.get("code") is not None:          # RT_INIT(구독 확인) · RT_FAIL 등
                    self.rec.event("ws_control", code=msg.get("code"), msg=str(msg.get("msg") or "")[:120])
                    if str(msg.get("code")) == "RT_INIT":
                        self.ready.set()
                    continue
                item = {"recv_ts": recv, "header": msg.get("header"), "body": msg.get("body")}
                self.messages.append(item)
                self.rec.write("o1_raw.jsonl", item)


def send(api: OverseasClient, rec: Recorder, sym: str, side: str, qty: int, price: str | None) -> dict[str, Any]:
    t0 = now()
    t = time.monotonic()
    out: dict[str, Any] = {"sent_ts": t0, "sym": sym, "side": side, "qty": qty, "price": price or "MKT"}
    try:
        body = api.order_limit(sym, side, price, qty) if price else api.order_market(sym, side, qty)
        out.update(result="ACCEPTED_RESPONSE", body=body)
    except ApiFailure as e:
        out.update(result="REJECTED", code=e.code, message=e.message, body=e.body)
    except NoResponse as e:
        out.update(result="UNKNOWN", message=str(e))
    out["latency_ms"] = round((time.monotonic() - t) * 1000)
    out["recv_ts"] = now()
    rec.write("order_calls.jsonl", out)
    rec.event("order", side=side, qty=qty, result=out["result"], latency_ms=out["latency_ms"])
    return out


def watch_history(api: OverseasClient, rec: Recorder, label: str, seconds: int = 15) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        t = now()
        try:
            rows = api.order_history("0")
            rec.write("order_history_raw.jsonl", {"ts": t, "phase": label, "rows": rows})
        except (ApiFailure, NoResponse) as e:
            rec.write("order_history_raw.jsonl", {"ts": t, "phase": label, "error": str(e)})
        time.sleep(1.0)


def summarize(feed: OrderFeed, out: Path) -> dict[str, Any]:
    keys: set[str] = set()
    by_order: dict[str, list[dict[str, Any]]] = {}
    for m in feed.messages:
        b = m.get("body") or {}
        if not isinstance(b, dict):
            continue
        keys |= set(b)
        no = str(b.get("ord_no") or "").strip().lstrip("0")
        if no:
            by_order.setdefault(no, []).append({k: b.get(k) for k in
                                                ("ord_sts", "ord_qty", "exec_qty", "per_exec_qty", "exec_no",
                                                 "exec_pric", "rem_ord_qty", "rcv_tm", "exec_tm")} | {"recv_ts": m["recv_ts"]})
    split = {no: rows for no, rows in by_order.items()
             if len({str(r.get("exec_no")) for r in rows if str(r.get("exec_no") or "").strip("0 ")}) > 1}
    s = {
        "o1_messages": len(feed.messages),
        "o1_fields": sorted(keys),
        "has_exec_qty": "exec_qty" in keys,
        "has_per_exec_qty": "per_exec_qty" in keys,
        "has_exec_no": "exec_no" in keys,
        "orders": by_order,
        "split_fill_orders": list(split),
        "cumulative_check": ("나눠 체결된 주문이 있어 판별 가능 — orders 의 exec_qty 가 늘어나는지 보세요"
                             if split else "나눠 체결된 주문이 없어 누적/이번 판별 불가 — 칸 존재 여부만 확인됨"),
    }
    (out / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return s


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sym", required=True, help="해외 종목코드 (예: MKUZ26 — 앱에서 확인)")
    ap.add_argument("--qty", type=int, default=2)
    ap.add_argument("--side", choices=["buy", "sell"], default="buy")
    ap.add_argument("--price", help="지정가(시장가를 받지 않는 거래소일 때). 진입·정리 모두 이 가격 근처로 직접 입력")
    ap.add_argument("--exit-price", help="정리 주문 지정가 (--price 를 쓸 때)")
    a = ap.parse_args()
    if not 1 <= a.qty <= 2:
        raise SystemExit("--qty 는 1~2 만 허용 (실측용 최소 수량)")

    out = Path("results") / f"fill_probe_{datetime.now():%Y%m%d_%H%M%S}"
    rec = Recorder(out)
    api = OverseasClient("paper", *keys_from_env(), out)        # 모의 환경 고정
    print(f"\n해외 **모의계좌**에 {a.sym} {a.side} {a.qty}계약 {'지정가 ' + a.price if a.price else '시장가'} 주문 후 "
          f"반대 주문으로 정리합니다.")
    if input("진행하려면 yes 를 입력하세요: ").strip().lower() != "yes":
        raise SystemExit("취소했습니다.")

    feed = OrderFeed(api, rec)
    feed.start()
    if not feed.ready.wait(20):
        rec.event("warn", message="20초 안에 O1 구독 확인(RT_INIT)을 못 받음 — 통보 없이 REST 기록만 남을 수 있음")
    start_pos = api.net_position(a.sym)
    rec.event("position_before", net=start_pos)

    entry = send(api, rec, a.sym, a.side, a.qty, a.price)
    watch_history(api, rec, "entry")
    exit_side = "sell" if a.side == "buy" else "buy"
    if entry["result"] == "REJECTED":
        rec.event("skip_exit", reason="진입 주문 거부")
    else:
        moved = api.net_position(a.sym) - start_pos
        if moved:
            send(api, rec, a.sym, exit_side, abs(moved), a.exit_price if a.price else None)
            watch_history(api, rec, "exit")
        else:
            rec.event("skip_exit", reason="포지션 변화 없음(미체결 가능) — 앱에서 미체결 주문을 확인·취소하세요")
    end_pos = api.net_position(a.sym)
    rec.event("position_after", net=end_pos, flat=(end_pos == start_pos))
    time.sleep(2)
    feed.stop_flag.set()
    s = summarize(feed, out)
    print("\n=== 요약 ===")
    print(f"O1 메시지 {s['o1_messages']}건 · exec_qty {s['has_exec_qty']} · per_exec_qty {s['has_per_exec_qty']} · "
          f"exec_no {s['has_exec_no']}")
    print(s["cumulative_check"])
    if end_pos != start_pos:
        print("!! 시작 전과 순포지션이 다릅니다. 앱에서 바로 확인·정리하세요.")
    print(f"기록: {out}")


if __name__ == "__main__":
    main()
