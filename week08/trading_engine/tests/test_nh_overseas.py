"""해외 연결의 변환 규칙 시험 — 12/4 해외 모의계좌 실측 원본(계좌 정보 제거본)을 그대로 넣어 확인한다."""
import json
import unittest
from datetime import datetime
from pathlib import Path

from engine.journal import KST
from engine.nh_domestic import _body_failure, group_order_rows, parse_o1
from engine.nh_overseas import OVERSEAS_FIELDS, NHOverseasConnection
from shared.contract import Order, OrderState

PROBE = Path(__file__).resolve().parents[1] / "results" / "overseas_probe_20261204"
NOW = datetime(2026, 12, 4, 17, 0, 0, tzinfo=KST)


def _lines(name):
    return [json.loads(l) for l in (PROBE / name).read_text(encoding="utf-8").splitlines() if l.strip()]


class OverseasO1(unittest.TestCase):
    def test_real_notices_accept_confirm_fill(self):
        fills = [parse_o1(m["body"], NOW) for m in _lines("o1_raw.jsonl")]
        first = [f for f in fills if f.order_id == "913"]
        self.assertEqual([f.state_code for f in first], ["1", "3", "6"])
        # 접수·확인 통보: "0000000" · "0" 으로 와도 체결로 세지 않고, err_cd "0" 을 오류로 보지 않음
        self.assertEqual([(f.fill_qty, f.exec_no, f.error_code) for f in first[:2]], [(None, "", ""), (None, "", "")])
        done = first[2]
        self.assertEqual((done.fill_qty, done.cum_qty, done.exec_no, done.price), (2, 2, "474", 12723.0))
        self.assertEqual(done.event_ts, datetime(2026, 12, 4, 16, 59, 31, tzinfo=KST))   # 14자리 시각


class OverseasHistory(unittest.TestCase):
    def test_real_history_rows(self):
        last = _lines("order_history_raw.jsonl")[-1]["rows"]
        rows = {r.order_id: r for r in group_order_rows(last, "overseas", NOW, OVERSEAS_FIELDS)}
        buy, sell = rows["913"], rows["914"]
        self.assertEqual((buy.side, buy.qty, buy.filled, buy.state, buy.avg_price), ("BUY", 2, 2, OrderState.FILLED, 12723.0))
        self.assertEqual((sell.side, sell.filled, sell.state), ("SELL", 2, OrderState.FILLED))
        self.assertEqual(buy.exch_time, datetime(2026, 12, 4, 16, 59, 31, tzinfo=KST))

    def test_accepted_row_before_fill(self):
        first = _lines("order_history_raw.jsonl")[0]["rows"]
        [r] = group_order_rows(first, "overseas", NOW, OVERSEAS_FIELDS)
        self.assertEqual((r.order_id, r.filled, r.state), ("913", 0, OrderState.ACCEPTED))

    def test_cumulative_rows_are_not_summed(self):
        # 같은 주문의 누적 줄이 두 번 와도(체결번호가 달라도) 더하지 않음 → 과대 계산 없음
        a = {"occurs1_ord_no": "0000000920", "occurs1_sym": "SFCZ26", "occurs1_trd_tp": "1", "occurs1_ord_qty": "0000004",
             "occurs1_exec_qty": "0000002", "occurs1_exec_no": "500", "occurs1_ord_rcv_tm": "20261208101500",
             "occurs1_cxl_qty": "0", "occurs1_rejt_rsn": "", "occurs1_ord_avg_pric": "12700"}
        b = dict(a, occurs1_exec_qty="0000004", occurs1_exec_no="501")
        [r] = group_order_rows([a, b], "overseas", NOW, OVERSEAS_FIELDS)
        self.assertEqual((r.filled, r.state), (4, OrderState.FILLED))


class OverseasRequests(unittest.TestCase):
    def setUp(self):
        self.c = NHOverseasConnection("https://example.invalid", "k", "s", env="nh_demo")

    def test_success_code_all_zero_is_not_failure(self):
        self.assertIsNone(_body_failure({"err_cd": "00000", "err_msg": "주문이 정상처리 되었습니다", "ord_no": "915"}))
        self.assertEqual(_body_failure({"err_cd": "7032", "err_msg": "시장가 불가"}), ("7032", "시장가 불가"))

    def test_payloads(self):
        o = Order("overseas", "SFCZ26", "SELL", 1)
        p = self.c._order_payload(o)
        self.assertEqual((p["qt_div_cd"], p["trd_div_cd"], p["glb_ord_tp_cd"], p["ord_pric"]), ("1", "2", "1", "0"))
        c = self.c._cancel_payload(o, "915", 1)
        self.assertEqual((c["qt_div_cd"], c["org_ord_no"]), ("3", "0000000915"))
        self.assertEqual(self.c.PATHS["cancel"], self.c.PATHS["order"])


if __name__ == "__main__":
    unittest.main()
