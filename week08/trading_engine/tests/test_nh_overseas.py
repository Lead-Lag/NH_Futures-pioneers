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


# 12/8 실측(results/overseas_cancel_probe_20261208_114243): 미체결 197 → 취소. 통보 4건의 핵심 칸 그대로.
CANCEL_NOW = datetime(2026, 12, 8, 11, 43, 0, tzinfo=KST)
N197_ACCEPT = {"ord_no": "0000000197", "org_ord_no": "", "mod_tp": "1", "ord_sts": "1", "ord_qty": "1",
               "exec_qty": "0000000", "cxl_qty": "0000000", "rem_ord_qty": "1", "err_cd": "", "sym": "SFCZ26",
               "trd_div": "1", "rcv_tm": ""}
N197_CONFIRM = dict(N197_ACCEPT, org_ord_no="0000000000", ord_sts="3", exec_qty="0", cxl_qty="0", err_cd="0",
                    rcv_tm="20261208114234")
N198_ACCEPT = {"ord_no": "0000000198", "org_ord_no": "0000000197", "mod_tp": "3", "ord_sts": "1", "ord_qty": "1",
               "exec_qty": "0000000", "cxl_qty": "0000000", "rem_ord_qty": "0000000", "err_cd": "", "sym": "SFCZ26",
               "trd_div": "1", "rcv_tm": ""}
N198_CONFIRM = dict(N198_ACCEPT, ord_sts="3", exec_qty="0", cxl_qty="1", rem_ord_qty="0", err_cd="0")


class OverseasCancelByNotice(unittest.TestCase):
    """해외 주문내역에는 취소된 미체결 주문이 안 나옴(12/8, inq_div 0~3) → 확인된 취소 통보로만 최종 상태를 만든다."""

    def _rows(self, notices):
        from engine.nh_overseas import notice_rows
        return {r.order_id: r for r in notice_rows(notices, "overseas", CANCEL_NOW)}

    def test_real_cancel_notices_make_canceled_row(self):
        rows = self._rows([N197_ACCEPT, N197_CONFIRM, N198_ACCEPT, N198_CONFIRM])
        self.assertEqual(list(rows), ["197"])                     # 취소 주문 198 자체는 주문으로 만들지 않음
        r = rows["197"]
        self.assertEqual((r.qty, r.filled, r.cancelled, r.state, r.side, r.symbol),
                         (1, 0, 1, OrderState.CANCELED, "BUY", "SFCZ26"))

    def test_cancel_not_yet_confirmed_gives_nothing(self):
        # ② 와 같은 순간: 취소 접수 통보(ord_sts 1, cxl_qty 0)만 있음 → 확정하지 않음
        self.assertEqual(self._rows([N197_ACCEPT, N197_CONFIRM, N198_ACCEPT]), {})

    def test_cancel_without_original_notice_gives_nothing(self):
        self.assertEqual(self._rows([N198_CONFIRM]), {})          # 원주문 수량을 모름 → 추측 금지

    def test_cancel_with_error_gives_nothing(self):
        self.assertEqual(self._rows([N197_CONFIRM, dict(N198_CONFIRM, err_cd="E1234")]), {})

    def test_partial_fill_then_cancel(self):
        o = dict(N197_CONFIRM, ord_qty="2")
        filled = dict(o, ord_sts="6", exec_qty="1", exec_avg_pric="13001.5")
        c = dict(N198_CONFIRM, ord_qty="1", cxl_qty="1")
        r = self._rows([o, filled, c])["197"]
        self.assertEqual((r.qty, r.filled, r.cancelled, r.state, r.avg_price), (2, 1, 1, OrderState.PARTIAL, 13001.5))

    def test_quantities_that_dont_add_up_give_nothing(self):
        o = dict(N197_CONFIRM, ord_qty="2")
        self.assertEqual(self._rows([o, N198_CONFIRM]), {})       # 2 주문인데 체결 0 + 취소 1 → 확정 안 함

    def test_orders_adds_notice_row_only_when_missing_from_history(self):
        from unittest import mock
        from engine.nh_domestic import NHDomesticConnection
        c = NHOverseasConnection("https://example.invalid", "k", "s", env="test")
        for b in (N197_ACCEPT, N197_CONFIRM, N198_ACCEPT, N198_CONFIRM):
            c._ws_handle(None, json.dumps({"header": {"action_code": "O1"}, "body": b}))
        with mock.patch.object(NHDomesticConnection, "orders", return_value=[]):
            got = c.orders()
        self.assertEqual([(r.order_id, r.state) for r in got], [("197", OrderState.CANCELED)])


class BookFeed(unittest.TestCase):
    """KB·FB 실시간 호가가 O1 과 같은 연결로 와도 주문 통보 처리를 방해하지 않고 1호가만 갱신."""

    def test_kb_fb_update_book_and_o1_still_parsed(self):
        from engine.nh_domestic import NHDomesticConnection
        from engine.nh_overseas import NHOverseasConnection
        import json as _j
        for cls, code, sym, bid, ask in ((NHDomesticConnection, "KB", "A756C000", "1471.3", "1471.4"),
                                         (NHOverseasConnection, "FB", "MKUZ26", "0.7599", "0.7600")):
            c = cls("http://127.0.0.1:1", "k", "s", env="local_test")
            c.watch_book(code, sym)
            self.assertIsNone(c.book_snapshot(sym))
            c._ws_handle(None, _j.dumps({"header": {"action_code": code, "action_sym": sym},
                                          "body": {"bid_pric_1": bid, "ask_pric_1": ask, "bid_qty_1": "3"}}))
            b = c.book_snapshot(sym)
            self.assertEqual((b["bid"], b["ask"], b["updates"]), (float(bid), float(ask), 1))
            c._ws_handle(None, _j.dumps({"header": {"action_code": code, "action_sym": sym},
                                          "body": {"bid_pric_1": "0", "ask_pric_1": ask}}))      # 비정상 호가는 무시
            self.assertEqual(c.book_snapshot(sym)["updates"], 1)
            got = []
            c.subscribe_orders = lambda cb: None
            c._order_cbs.append(got.append)
            c._ws_handle(None, _j.dumps({"header": {"action_code": "O1"}, "body": {}}))         # O1 경로는 그대로
            c.close()
