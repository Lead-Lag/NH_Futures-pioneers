"""ws_quotes 분석: 국내가 먼저 움직이고 MKU 가 5초 늦게 따라오는 가짜 시세 → 따라온 비율·지연이 그렇게 나오나."""
import json
import random
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from engine.journal import KST
from tools.ws_quotes import analyze, render


class Analyze(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, lag_s=5.0, delay_s=0.4):
        rnd = random.Random(1)
        t0 = datetime(2026, 12, 10, 9, 0, tzinfo=KST)
        path, px, rows = [], 1320.0, []
        for i in range(1800):                      # 30분, 1초마다 국내 체결
            px += rnd.choice((-0.1, 0, 0, 0.1))
            path.append(px)
            t = t0 + timedelta(seconds=i)
            rows.append({"recv": (t + timedelta(seconds=delay_s)).isoformat(timespec="milliseconds"),
                         "t": (t + timedelta(seconds=delay_s)).timestamp(), "code": "KA", "sym": "A756C000",
                         "bid_best_pric": f"{px - 0.05:.2f}", "ask_best_pric": f"{px + 0.05:.2f}", "exch_tm": t.strftime("%H%M%S")})
            if i % 3 == 0 and i >= lag_s:          # MKU 는 3초마다, lag 초 전 국내 가격을 반영
                p = 1000 / path[int(i - lag_s)]
                rows.append({"recv": t.isoformat(timespec="milliseconds"), "t": t.timestamp(), "code": "FA", "sym": "MKUZ26",
                             "bid_best_pric": f"{p - 0.00005:.6f}", "ask_best_pric": f"{p + 0.00005:.6f}",
                             "exch_tm": (t - timedelta(hours=1)).strftime("%H%M%S"), "ko_exec_tm": t.strftime("%H%M%S")})
        (self.tmp / "ticks.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        (self.tmp / "events.jsonl").write_text(json.dumps({"msg": "끊김: test"}) + "\n")

    def test_lagged_follower_detected(self):
        self._write()
        s = analyze(self.tmp)
        ll = s["lead_lag"]
        self.assertLess(ll["mku_follows_dom"]["1"], 0.35)
        self.assertGreater(ll["mku_follows_dom"]["10"], 0.8)
        self.assertIn(ll["half_mku_follows_dom"], (5, 10))
        self.assertIsNone(ll["half_dom_follows_mku"])
        self.assertEqual(s["disconnects"], 1)
        self.assertAlmostEqual(s["feed_delay_s"]["dom"]["median"], 0.4, places=1)
        self.assertAlmostEqual(s["feed_delay_s"]["mku"]["median"], 0.0, places=1)   # ko_exec_tm(한국 시각) 사용
        self.assertIn("국내 → MKU", render(s))


    def test_book_feed_preferred(self):
        self._write()
        rows = [json.loads(x) for x in (self.tmp / "ticks.jsonl").read_text().splitlines()]
        extra = []
        for r in rows:                              # 같은 시각에 호가 메시지도 하나씩 (값은 체결 쪽과 같게)
            b = dict(r)
            b["code"] = "KB" if r["code"] == "KA" else "FB"
            b["bid_pric_1"], b["ask_pric_1"] = r["bid_best_pric"], r["ask_best_pric"]
            extra.append(b)
        (self.tmp / "ticks.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows + extra))
        s = analyze(self.tmp)
        self.assertEqual(s["price_source"], {"dom": "호가(KB·FB)", "mku": "호가(KB·FB)"})
        self.assertEqual(s["ticks"]["KB"], s["ticks"]["KA"])
        self.assertAlmostEqual(s["feed_delay_s"]["dom"]["median"], 0.4, places=1)   # 지연은 체결로만
        self.assertIn("KB", render(s))
