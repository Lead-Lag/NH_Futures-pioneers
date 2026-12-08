"""지연 장치의 시각 바꾸기 규칙 시험 (clock_skew)."""
import unittest

from tools.fault_proxy import MODES, LateVisible, _shift_hhmmss


class ShiftTime(unittest.TestCase):
    def test_lab_format_keeps_suffix(self):
        self.assertEqual(_shift_hhmmss("150005000", -1), "150004000")    # 시험 서버 형식 HHMMSS + 000

    def test_minute_and_midnight_boundaries(self):
        self.assertEqual(_shift_hhmmss("150000", -1), "145959")
        self.assertEqual(_shift_hhmmss("000000000", -1), "235959000")

    def test_non_time_left_alone(self):
        self.assertEqual(_shift_hhmmss("", -1), "")
        self.assertEqual(_shift_hhmmss("abc", -1), "abc")


class Modes(unittest.TestCase):
    def test_only_late_visible_hides_rows(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            for mode in MODES:
                f = LateVisible(6.0, Path(d) / f"{mode}.jsonl", mode)
                f.order_no, f.until = "O000001", float("inf")
                try:
                    self.assertEqual(f.hidden("O000001"), mode == "late_visible")
                finally:
                    f.close()          # Windows 는 열린 파일이 있으면 임시 폴더를 지우지 못함

    def test_unknown_mode_rejected(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d, self.assertRaises(ValueError):
            LateVisible(6.0, Path(d) / "x.jsonl", "nope")
