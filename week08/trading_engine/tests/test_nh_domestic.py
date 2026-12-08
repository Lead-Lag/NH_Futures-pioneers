"""국내 연결부의 변환 규칙 시험 (네트워크 없음)."""
import unittest
from datetime import datetime

from engine.journal import KST
from engine.nh_domestic import group_order_rows, parse_o1
from shared.contract import OrderState

NOW = datetime(2026, 12, 4, 13, 0, 0, tzinfo=KST)


def row(no, qty, exec_qty, exec_no, tm="125959", cxl="0", rej="", price="100000", side="1", sym="A116C000"):
    return {"occurs1_ord_no": no, "occurs1_sym": sym, "occurs1_trd_div": side, "occurs1_ord_qty": str(qty),
            "occurs1_exec_qty": str(exec_qty), "occurs1_exch_exec_no": exec_no, "occurs1_exch_rcv_tm": tm,
            "occurs1_cxl_qty": cxl, "occurs1_ord_rejt_rsn": rej, "occurs1_exec_pric": price,
            "occurs1_avg_exec_pric": ""}


class GroupRows(unittest.TestCase):
    def test_real_nh_one_row_per_execution_is_summed(self):
        rows = [row("0000000012", 10, 4, "E1", price="100000"), row("0000000012", 10, 6, "E2", price="100100")]
        [r] = group_order_rows(rows, "domestic", NOW)
        self.assertEqual((r.order_id, r.filled, r.state), ("12", 10, OrderState.FILLED))
        self.assertAlmostEqual(r.avg_price, 100060)

    def test_same_execution_twice_is_not_double_counted(self):
        rows = [row("12", 10, 4, "E1"), row("12", 10, 4, "E1")]
        [r] = group_order_rows(rows, "domestic", NOW)
        self.assertEqual((r.filled, r.state), (4, OrderState.PARTIAL))

    def test_lab_cumulative_single_row_and_nine_digit_time(self):
        [r] = group_order_rows([row("O000001", 1, 1, "HO000001", tm="125958000", side="2")], "domestic", NOW)
        self.assertEqual((r.side, r.filled, r.state), ("SELL", 1, OrderState.FILLED))
        self.assertEqual(r.exch_time, datetime(2026, 12, 4, 12, 59, 58, tzinfo=KST))

    def test_cancel_and_reject_states(self):
        [c] = group_order_rows([row("5", 3, 1, "E1", cxl="2")], "domestic", NOW)
        self.assertEqual(c.state, OrderState.PARTIAL)
        [c0] = group_order_rows([row("6", 3, 0, "", cxl="3")], "domestic", NOW)
        self.assertEqual(c0.state, OrderState.CANCELED)
        [j] = group_order_rows([row("7", 1, 0, "", rej="증거금 부족")], "domestic", NOW)
        self.assertEqual((j.state, j.reject_reason), (OrderState.REJECTED, "증거금 부족"))

    def test_missing_time_is_none(self):
        [r] = group_order_rows([row("8", 1, 0, "", tm="")], "domestic", NOW)
        self.assertIsNone(r.exch_time)


class ParseO1(unittest.TestCase):
    def test_fill_uses_per_and_cumulative(self):
        f = parse_o1({"ord_no": "0000000012", "ord_sts": "4", "exec_qty": "6", "per_exec_qty": "2",
                      "exec_no": "77", "exec_pric": "100100", "exec_tm": "130001"}, NOW)
        self.assertEqual((f.order_id, f.fill_qty, f.cum_qty, f.exec_no, f.state_code), ("12", 2, 6, "77", "4"))

    def test_accept_notice_has_no_execution(self):
        f = parse_o1({"ord_no": "12", "ord_sts": "1", "exec_qty": "0", "per_exec_qty": "0", "exec_no": ""}, NOW)
        self.assertEqual((f.fill_qty, f.exec_no, f.cum_qty), (None, "", 0))

    def test_reject_code_kept(self):
        f = parse_o1({"ord_no": "12", "ord_sts": "9", "err_cd": "SECOND_LEG_REJECTED"}, NOW)
        self.assertEqual(f.error_code, "SECOND_LEG_REJECTED")


if __name__ == "__main__":
    unittest.main()
