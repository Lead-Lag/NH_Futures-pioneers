"""실행 엔진 단위 시험 — 키 없이, 가상 시계로 몇 초 안에 끝난다.

    python -m unittest discover tests
"""
from __future__ import annotations

import json
import math
import shutil
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from engine.executor import Executor, Leg, TradeIntent
from engine.journal import Journal
from shared.contract import ENV_NH_DEMO, Order, OrderState, Rules, TradeState, exposure_time_limit
from tests.fakes import FakeClock, FakeConnection


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.clock = FakeClock()
        self.dom = FakeConnection("domestic", self.clock)
        self.ovs = FakeConnection("overseas", self.clock)
        self.j = Journal(self.tmp, "run_test", "local_test", clock_now=self.clock.now)
        self.ex = Executor({"domestic": self.dom, "overseas": self.ovs}, self.j, Rules(), self.clock)
        self.ex.sync_from_balance()

    def tearDown(self):
        self.j.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def pair(self, tid="T1", qty_s=10, qty_h=1):
        # 실행 전략: 거래가 얇은 하이닉스 먼저
        return TradeIntent(tid, [Leg("H", Order("domestic", "HYNIX", "SELL", qty_h)),
                                 Leg("S", Order("domestic", "SAMSUNG", "BUY", qty_s))])

    def kinds(self, action):
        return [e for e in self.j.records if e.payload.get("action") == action]


class NormalCases(Base):
    def test_two_legs_complete(self):
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.COMPLETE)
        self.assertEqual(self.ex.positions, {("domestic", "HYNIX"): -1, ("domestic", "SAMSUNG"): 10})
        self.assertTrue(all(r.confirm == "ws" for r in res.legs))
        state = json.loads((self.tmp / "run_test" / "engine_state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["trades"]["T1"], "COMPLETE")
        self.assertFalse(state["blocked"])

    def test_same_order_number_in_two_accounts(self):
        # 국내·해외 계좌가 같은 주문번호(1001)를 매겨도 체결·상태가 섞이지 않아야 함
        self.dom.id_prefix = self.ovs.id_prefix = ""
        intent = TradeIntent("T9", [Leg("OVS", Order("overseas", "SFCZ26", "BUY", 1)),
                                    Leg("DOM", Order("domestic", "A116C000", "SELL", 3))])
        res = self.ex.execute(intent)
        self.assertEqual(res.state, TradeState.COMPLETE)
        self.assertEqual([l.filled for l in res.legs], [1, 3])
        self.assertEqual(set(self.ex.orders), {"overseas:1001", "domestic:1001"})

    def test_three_legs_two_accounts(self):
        intent = TradeIntent("T2", [Leg("MKU", Order("overseas", "MKUZ26", "BUY", 1)),
                                    Leg("USD", Order("domestic", "USDF", "SELL", 2)),
                                    Leg("HEDGE", Order("domestic", "K200", "BUY", 1))])
        res = self.ex.execute(intent)
        self.assertEqual(res.state, TradeState.COMPLETE)
        self.assertEqual(self.ex.positions[("overseas", "MKUZ26")], 1)
        self.assertEqual(self.ex.positions[("domestic", "USDF")], -2)

    def test_rest_confirm_when_no_notifications(self):
        self.dom.notify = False
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.COMPLETE)
        self.assertTrue(all(r.confirm == "rest" for r in res.legs))

    def test_duplicate_notifications_not_double_counted(self):
        self.dom.duplicate_notify = True
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.COMPLETE)
        fills = [e for e in self.j.records if e.kind == "fill"]
        self.assertTrue(any(e.payload["duplicate"] for e in fills))
        self.assertEqual(max(e.payload["engine_cum"] for e in fills if e.order_id == res.legs[1].order_id), 10)

    def test_mixed_environments_refused(self):
        other = FakeConnection("overseas", self.clock, env=ENV_NH_DEMO)
        with self.assertRaises(ValueError):
            Executor({"domestic": self.dom, "overseas": other}, self.j, Rules(), self.clock)


class Scenario1ResponseLost(Base):
    """① 접수 후 응답 유실: 서버엔 주문이 있고 응답만 사라짐."""

    def test_found_in_order_history_without_resend(self):
        self.dom.drop_response_next = 1
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.COMPLETE)
        self.assertEqual(self.dom.place_calls, 2)              # 재전송 없음 (다리 두 개 = 두 번)
        self.assertEqual(len(self.dom.ledger), 2)              # 중복 주문 0
        self.assertEqual(len(self.kinds("unknown_query")), 1)  # 1.5초 첫 조회에서 찾음

    def test_boundary_second_still_found(self):
        # 거래소 시각이 전송보다 0.6초 앞서 찍히고 초 단위로 잘림 → 4주차 규칙(전송한 초 이후만)은 놓침
        self.clock.t = self.clock.t.replace(microsecond=300_000)
        self.dom.exch_time_shift_s = -0.6
        self.dom.drop_response_next = 1
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.COMPLETE)
        self.assertEqual(len(self.dom.ledger), 2)

    def test_ambiguous_candidates_stop_safely(self):
        self.dom.inject_order(Order("domestic", "HYNIX", "SELL", 1), filled=1)   # 같은 조건의 다른 주문
        self.dom.drop_response_next = 1
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.BROKEN)
        self.assertTrue(self.ex.blocked)
        self.assertEqual(self.dom.place_calls, 1)              # 추측도 재전송도 안 함
        self.assertEqual(len(self.kinds("unknown_ambiguous")), 1)

    def test_lost_before_accept_stops_at_limit(self):
        self.dom.lose_before_accept_next = 1
        t0 = self.clock.now()
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.BROKEN)
        self.assertEqual(res.legs[0].state, OrderState.UNKNOWN)
        self.assertEqual(len(self.dom.ledger), 0)              # 재전송 없음
        waited = (self.clock.now() - t0).total_seconds()
        self.assertAlmostEqual(waited, 12.0, delta=0.2)        # 해소 한도 = 전송 후 12초
        self.assertEqual(len(self.kinds("unknown_query")), 12)  # 1.5, 2.5 … 11.5초 11번 + 한도 12초에 마지막 1번

    def test_blocked_engine_refuses_next_trade(self):
        self.dom.lose_before_accept_next = 1
        self.ex.execute(self.pair("T1"))
        calls = self.dom.place_calls
        res = self.ex.execute(self.pair("T2"))
        self.assertEqual(res.state, TradeState.ABORTED)
        self.assertEqual(self.dom.place_calls, calls)          # 주문이 나가지 않음


class Scenario2FillBeforeCancel(Base):
    """② 취소 직전 체결: 체결 대기 초과 → 취소 요청 → 그 직전에 체결됨."""

    def test_final_quantity_read_after_cancel(self):
        self.dom.fill_mode = {"SAMSUNG": "fill_on_cancel"}
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.COMPLETE)
        self.assertEqual(res.legs[1].state, OrderState.FILLED)
        self.assertEqual(self.ex.positions[("domestic", "SAMSUNG")], 10)
        self.assertEqual(self.dom.balance()["SAMSUNG"], 10)    # 엔진 = 서버 원장


class Scenario3SecondLegRejected(Base):
    """③ 두 번째 다리 거절: 첫 다리를 되돌린다."""

    def test_first_leg_unwound(self):
        self.dom.reject_symbols = {"SAMSUNG"}
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.UNWOUND)
        self.assertEqual(res.legs[1].state, OrderState.REJECTED)
        self.assertEqual(len(res.unwinds), 1)
        self.assertEqual(self.ex.positions.get(("domestic", "HYNIX"), 0), 0)
        self.assertEqual(self.dom.balance().get("HYNIX", 0), 0)
        self.assertFalse(self.ex.blocked)

    def test_first_leg_rejected_aborts(self):
        self.dom.reject_symbols = {"HYNIX"}
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.ABORTED)
        self.assertEqual(self.dom.place_calls, 1)

    def test_unwind_unknown_stops_safely(self):
        self.dom.reject_symbols = {"SAMSUNG"}
        orig = self.dom.place

        def place(order, timeout_s):        # 되돌리는 주문은 서버에 닿지 않음
            if order.symbol == "HYNIX" and order.side == "BUY":
                self.dom.lose_before_accept_next = 1
            return orig(order, timeout_s)
        self.dom.place = place
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.BROKEN)
        self.assertTrue(self.ex.blocked)


class Rule(unittest.TestCase):
    def test_exposure_time_limit(self):
        moves = {10: [50_000] * 991 + [100_000] * 9, 12: [50_000] * 992 + [100_000] * 8,
                 13: [50_000] * 989 + [100_000] * 11}
        self.assertEqual(exposure_time_limit(moves, 100_000, 0.01), 12)
        self.assertTrue(math.isnan(exposure_time_limit({1: [200_000]}, 100_000)))


if __name__ == "__main__":
    unittest.main()


class DedicatedAccount(Base):
    """엔진 전용 계좌(Rules.dedicated_account=True): 주문을 특정하지 못한 다리를 잔고 차이로 해소."""

    def setUp(self):
        super().setUp()
        self.ex.rules = Rules(dedicated_account=True)

    def test_ambiguous_with_resting_external_order_unwinds_by_balance(self):
        # 외부 주문이 섞인 사례(ambiguous_order_candidates)와 같은 상황: 같은 조건의 다른 주문은 미체결로 남아 있고, 내 주문만 체결됨 → 잔고 −1
        other = self.dom.inject_order(Order("domestic", "HYNIX", "SELL", 1))
        self.dom.drop_response_next = 1
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.UNWOUND)
        self.assertEqual((res.legs[0].filled, res.legs[0].confirm), (1, "balance"))
        self.assertEqual(self.dom.balance(), {})                       # 노출 0으로 정리
        self.assertEqual(self.dom.ledger[other].cancelled, 0)           # 다른 주문은 건드리지 않음
        self.assertIn(other, self.ex.blocked)                           # 미확정 미체결 주문 → 신규 주문은 계속 차단
        self.assertEqual(self.dom.place_calls, 2)                       # 첫 다리 1번 + 되돌리기 1번 (재전송 없음)

    def test_balance_difference_too_big_still_stops(self):
        # 다른 주문도 체결돼 잔고 −2: 내 다리(매도 1)로 설명할 수 없음 → 지금처럼 멈춤
        self.dom.inject_order(Order("domestic", "HYNIX", "SELL", 1), filled=1)
        self.dom.drop_response_next = 1
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.BROKEN)
        self.assertEqual(self.dom.place_calls, 1)

    def test_nothing_visible_and_no_balance_change_still_stops(self):
        # 후보도 안 보이고 잔고 차이 0: 「유실」인지 「접수됐지만 아직 안 보임」인지 모름 → 잔고로 끝내지 않고 멈춤
        self.dom.lose_before_accept_next = 1
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.BROKEN)
        self.assertTrue(self.ex.blocked)
        self.assertEqual(self.dom.place_calls, 1)

    def test_nothing_visible_but_fully_filled_in_balance_unwinds(self):
        # 주문내역엔 안 보이지만 잔고에 다리 전량(−1)이 반영 → 더 체결될 수량이 없으므로 잔고로 해소하고 되돌림
        self.dom.drop_response_next = 1
        self.dom.hide_from_history = True
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.UNWOUND)
        self.assertEqual(self.dom.balance(), {})

    def test_shared_account_default_still_stops(self):
        self.ex.rules = Rules()
        self.dom.inject_order(Order("domestic", "HYNIX", "SELL", 1))
        self.dom.drop_response_next = 1
        self.assertEqual(self.ex.execute(self.pair()).state, TradeState.BROKEN)


class JournalLocked(unittest.TestCase):
    def test_locked_state_file_does_not_stop_engine(self):
        from unittest import mock
        tmp = Path(tempfile.mkdtemp())
        try:
            j = Journal(tmp, "r", "local_test")
            with mock.patch("pathlib.Path.replace", side_effect=PermissionError("locked")), \
                    mock.patch("engine.journal.time.sleep"):
                j.write_state({"a": 1})                      # 예외 없이 지나가야 함
            self.assertEqual(j.records[-1].payload.get("action"), "state_file_locked")
            j.write_state({"a": 2})                          # 잠금이 풀리면 정상 갱신
            self.assertEqual(json.loads((tmp / "r" / "engine_state.json").read_text(encoding="utf-8")), {"a": 2})
            j.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class LateResponse(Base):
    """응답 대기(2.5초) 뒤 UNKNOWN 이어도 요청을 끊지 않고, 늦게 온 응답의 주문번호를 근거로 쓴다."""

    def test_ambiguous_resolved_by_late_response(self):
        other = self.dom.inject_order(Order("domestic", "HYNIX", "SELL", 1))   # 외부 주문이 섞인 사례와 같은 상황
        self.dom.drop_response_next = 1
        self.dom.late_response_after_s = 6.0
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.COMPLETE)
        self.assertNotEqual(res.legs[0].order_id, other)                      # 남의 주문을 고르지 않음
        self.assertEqual(len(self.kinds("unknown_ambiguous")), 1)
        self.assertEqual(len(self.kinds("late_response")), 1)
        self.assertFalse(self.ex.blocked)
        self.assertEqual(self.dom.ledger[other].cancelled, 0)

    def test_late_response_after_limit_is_not_used(self):
        self.dom.inject_order(Order("domestic", "HYNIX", "SELL", 1))
        self.dom.drop_response_next = 1
        self.dom.late_response_after_s = 20.0                                 # 해소 한도(12초) 뒤 → 쓰지 않음
        res = self.ex.execute(self.pair())
        self.assertEqual(res.state, TradeState.BROKEN)
        self.assertEqual(len(self.kinds("late_response")), 0)


class _LimitBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.clock = FakeClock()
        self.dom = FakeConnection("domestic", self.clock)
        self.ovs = FakeConnection("overseas", self.clock)
        self.j = Journal(self.tmp, "run_test", "local_test", clock_now=self.clock.now)
        self.ex = Executor({"domestic": self.dom, "overseas": self.ovs}, self.j, Rules(dedicated_account=True), self.clock)
        self.ex.sync_from_balance()

    def tearDown(self):
        self.j.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _intent(self, wait=20.0):  # noqa: E301
        return TradeIntent("L1", [Leg("mku", Order("overseas", "MKU", "BUY", 1, "LMT", 0.7582), wait),
                                  Leg("dom", Order("domestic", "USD", "BUY", 2))])



class LimitLeg(_LimitBase):
    """지정가 첫 다리(데모의 MKU): 기다렸다가 안 체결되면 취소 → 아무것도 안 남음, 체결되면 둘째 다리 바로 시장가."""

    def test_unfilled_limit_is_cancelled_and_aborts_flat(self):
        self.ovs.fill_mode = {"MKU": "never"}
        t0 = self.clock.now()
        res = self.ex.execute(self._intent(wait=20.0))
        self.assertEqual(res.state, TradeState.ABORTED)
        self.assertEqual(self.dom.place_calls, 0)                         # 둘째 다리는 보내지 않음
        self.assertEqual(res.legs[0].state.value, "CANCELED")
        self.assertGreaterEqual((res.legs[0].done_ts - t0).total_seconds(), 20.0)   # 지정가 대기 시간을 지킴
        self.assertEqual(self.ovs.balance(), {})

    def test_limit_filled_while_waiting_then_hedge_completes(self):
        self.ovs.fill_mode, self.ovs.fill_delay_s = {"MKU": "delayed"}, 6.0
        res = self.ex.execute(self._intent(wait=20.0))
        self.assertEqual(res.state, TradeState.COMPLETE)
        self.assertLess(res.one_leg_ms, 2_000)               # 노출은 첫 다리 「체결」부터: 6초 대기는 노출이 아님
        self.assertEqual(self.ovs.balance(), {"MKU": 1})
        self.assertEqual(self.dom.balance(), {"USD": 2})

    def test_fill_during_cancel_is_detected_and_hedged(self):
        # 대기 끝에 취소를 보냈는데 그 직전에 체결 → 취소 거절. 최종 수량을 주문내역으로 확인해 둘째 다리 진행
        self.ovs.fill_mode = {"MKU": "fill_on_cancel"}
        res = self.ex.execute(self._intent(wait=10.0))
        self.assertEqual(res.legs[0].state.value, "FILLED")
        self.assertEqual(res.state, TradeState.COMPLETE)
        self.assertEqual(self.ovs.balance(), {"MKU": 1})

    def test_market_leg_keeps_default_wait(self):
        self.ovs.fill_mode = {"MKU": "never"}
        t0 = self.clock.now()
        res = self.ex.execute(TradeIntent("M1", [Leg("mku", Order("overseas", "MKU", "BUY", 1))]))
        self.assertLess((res.legs[0].done_ts - t0).total_seconds(), 8.0 + 12.0 + 1)
        self.assertGreaterEqual((res.legs[0].done_ts - t0).total_seconds(), 8.0)


class BothLimit(_LimitBase):
    """운영진 제안처럼 두 다리 모두 지정가. 둘째(헤지) 다리가 대기 안에 안 체결되면 남은 수량을 시장가로 보충."""

    def _both(self, wait2=3.0, fallback=True):
        return TradeIntent("B1", [Leg("mku", Order("overseas", "MKU", "BUY", 1, "LMT", 0.7582), 20.0),
                                  Leg("dom", Order("domestic", "USD", "BUY", 2, "LMT", 1319.0), wait2, fallback)])

    def test_both_limit_filled(self):
        self.dom.fill_mode, self.dom.fill_delay_s = {"USD": "delayed"}, 2.0
        res = self.ex.execute(self._both())
        self.assertEqual(res.state, TradeState.COMPLETE)
        self.assertEqual([r.name for r in res.legs], ["mku", "dom"])

    def test_hedge_limit_unfilled_falls_back_to_market(self):
        self.dom.fill_mode = {"USD": "never"}
        calls = []
        orig = self.dom.place

        def place(order, timeout_s):
            calls.append(order.type)
            if order.type == "MKT":
                self.dom.fill_mode = {}
            return orig(order, timeout_s)
        self.dom.place = place
        res = self.ex.execute(self._both(wait2=3.0))
        self.assertEqual(res.state, TradeState.COMPLETE)
        self.assertEqual(calls, ["LMT", "MKT"])                       # 취소 확인 뒤 남은 수량만 시장가 1번
        self.assertEqual([r.name for r in res.legs], ["mku", "dom", "dom-mkt"])
        self.assertEqual(self.dom.balance(), {"USD": 2})
        self.assertLess(res.one_leg_ms, 12_000)                       # 대기 3초 + 취소 확인 + 시장가 < 해소 한도

    def test_hedge_limit_without_fallback_unwinds(self):
        self.dom.fill_mode = {"USD": "never"}
        res = self.ex.execute(self._both(fallback=False))
        self.assertEqual(res.state, TradeState.UNWOUND)
        self.assertEqual(self.ovs.balance(), {})
