"""데모 전략(국내 미국달러 F ↔ SGX 미니 원달러) 규칙 시험 — 키 없이."""
import math
import unittest

from tools.demo_leadlag import (SpreadSignal, bundle_legs, bundle_pnl_krw, last_price, resolve_limit,
                                to_krw_per_usd)


class Units(unittest.TestCase):
    def test_mku_converted_to_krw_per_usd(self):
        # 12/8 조회값: 국내 1,319.10 · MKU 0.75820 → 1,318.9원/달러 (두 시장 차이 약 0.2원)
        self.assertAlmostEqual(to_krw_per_usd(0.75820), 1318.91, places=2)

    def test_bundle_is_hedged_same_side_mku_first(self):
        legs = bundle_legs("BUY", "t1_in")
        self.assertEqual([(l.order.account, l.order.symbol, l.order.side, l.order.qty) for l in legs],
                         [("overseas", "MKUZ26", "BUY", 1), ("domestic", "A756C000", "BUY", 2)])

    def test_pnl_hedge_mostly_cancels(self):
        # 달러가 1원 오름: 국내 매수 2계약 +2만 원 · MKU(원화 가격) 하락으로 매수 1계약 손실 ≈ −1.9만 원
        entry = {"dom": 1319.0, "mku": 1000 / 1319.0}
        exit_ = {"dom": 1320.0, "mku": 1000 / 1320.0}
        pnl = bundle_pnl_krw("BUY", entry, exit_, 1320.0)
        self.assertLess(abs(pnl), 2_000)                     # 헤지라 순손익은 작다
        self.assertIsNone(bundle_pnl_krw("BUY", {"dom": 1319.0, "mku": 0}, exit_, 1320.0))


class Signal(unittest.TestCase):
    def test_no_signal_until_window_full(self):
        s = SpreadSignal(window=5)
        self.assertEqual([s.update(x) for x in (0.1, 0.2, 0.1, 0.2, 0.1)], [None] * 5)

    def test_entry_direction_and_exit(self):
        s = SpreadSignal(window=4, entry_z=2.0, exit_z=0.5, max_hold_s=300, min_hold_s=30)
        for x in (0.0, 0.2, 0.0, 0.2):
            s.update(x)
        z = s.update(1.0)                                     # 국내가 크게 비싸짐
        self.assertGreater(z, 2.0)
        self.assertEqual(s.decide("", z, 0), "SELL")
        self.assertEqual(s.decide("", -z, 0), "BUY")
        self.assertEqual(s.decide("SHORT", 0.3, 10), "")         # 최소 보유 30초 전에는 청산 안 함
        self.assertEqual(s.decide("SHORT", 0.3, 40), "EXIT")
        self.assertEqual(s.decide("SHORT", 1.5, 40), "")
        self.assertEqual(s.decide("SHORT", 1.5, 300), "EXIT")   # 보유 시간 초과

    def test_flat_spread_gives_no_z(self):
        s = SpreadSignal(window=3)
        for _ in range(3):
            s.update(0.2)
        self.assertIsNone(s.update(0.2))


class Limit(unittest.TestCase):
    def test_limit_from_quotes(self):
        # 1초마다: 국내는 매초 0.1원씩 오르고, MKU 는 고정 → 국내만 들 때 2계약 × 1만 × 0.1h 원 = 2,000h 원
        rows = [{"t": float(i), "dom": 1319.0 + 0.1 * i, "mku": 0.7582} for i in range(200)]
        r = resolve_limit(rows, budget=100_000)
        self.assertEqual(r["limit_dom_only_s"], 49.0)          # 0.1원/초 → 50초에 10만 원 → 49초
        self.assertEqual(r["limit_mku_only_s"], 120.0)        # MKU 고정 → 측정 범위 끝
        rows = [{"t": float(i), "dom": 1319.0 + 1.0 * i, "mku": 0.7582} for i in range(200)]
        r = resolve_limit(rows, budget=100_000)
        self.assertEqual(r["limit_dom_only_s"], 4.0)           # 1원/초 → 5초에 10만 원 → 4초
        self.assertEqual(r["limit_s"], 4.0)



class Parse(unittest.TestCase):
    def test_last_price_flat_and_occurs(self):
        self.assertEqual(last_price({"sym_nm": "미국달러 F 202612", "last_pric": "1319.10"}), 1319.10)
        self.assertEqual(last_price({"Occurs1": [{"occurs1_last_pric": "0.75825"}]}), 0.75825)
        self.assertIsNone(last_price({"last_pric": "0"}))
        self.assertIsNone(last_price({}))


class Book(unittest.TestCase):
    def test_mid_from_bid_ask_both_formats(self):
        from tools.demo_leadlag import book
        b = book({"last_pric": "1319.10", "bid_pric": "1319.00", "ask_pric": "1319.20"})        # 국내(2주차 칸)
        self.assertEqual((b["basis"], round(b["px"], 2)), ("mid", 1319.10))
        o = book({"Occurs1": [{"occurs1_last_pric": "0.75820", "occurs1_bid_pric": "0.7581",
                               "occurs1_ask_pric": "0.7583"}]})                                    # 해외(3주차 칸)
        self.assertEqual((o["basis"], round(o["px"], 5)), ("mid", 0.7582))

    def test_missing_or_crossed_book_falls_back_to_last(self):
        from tools.demo_leadlag import book
        self.assertEqual(book({"last_pric": "1319.1"})["basis"], "last")
        b = book({"last_pric": "1319.1", "bid_pric": "1320", "ask_pric": "1319"})                # 뒤집힌 호가
        self.assertEqual((b["basis"], b["px"], b["bid"]), ("last", 1319.1, None))
