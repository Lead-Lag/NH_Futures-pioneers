"""국내 미국달러 F 와 SGX 미니 원달러(MKU) 중 어느 쪽이 먼저 움직이는지, 따라오는 데 몇 초 걸리는지 — 기록된 시세로만.

주문·키 없음. 데모 실행이 남긴 quotes.csv(약 1초 간격, 매수·매도 1호가)를 1초 격자로 맞춘 뒤 본다.
  가격     두 상품 모두 호가 중간값. MKU 는 1000 ÷ 가격으로 원/달러 환산(국내와 같은 단위)
  따라온 비율(h초)   지금 1초 동안 국내가 1원 움직였을 때, 그 직전부터 h초 뒤까지 MKU 환산 가격이 같은 방향으로
                    평균 몇 원 움직였나(회귀 기울기). 1.0 이면 다 따라옴. 반대 방향(MKU → 국내)도 같은 방법으로 계산
  절반 따라온 시간   따라온 비율이 처음 0.5 이상이 되는 h

해석 주의
  · 1초 간격 조회라 1초보다 짧은 시차는 보이지 않는다(두 상품을 차례로 조회 — 같은 순간 값도 아님)
  · MKU 호가 1틱(0.0001)은 원/달러로 약 0.17원 = 국내 약 1.7틱. 틱이 굵어서 작은 움직임은 몇 번 쌓여야 반영된다
    → 대조 계산: 국내 가격을 「같은 순간에」 MKU 틱으로만 반올림한 가짜 MKU 를 만들면 0초부터 따라온 비율 ≈ 1.0
      (반올림은 잡음만 늘리고 늦춤은 만들지 않음). 그래서 측정된 늦음은 틱 탓이 아니다
  · 모의서버 시세 전달 지연도 섞여 있을 수 있다(실제 거래소 시차와 구분 불가)

    python -m tools.measure_leadlag      → results/leadlag_measure.md · results/leadlag_measure.json
"""
from __future__ import annotations

import csv
import json
import math
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = {"demo_20261209_094929": "60분 시세 기록", "demo_20261209_105628": "데모 1차(12분)",
        "demo_20261209_110923": "데모 2차(20분)"}
HORIZONS = [0, 1, 2, 3, 5, 10, 15, 20, 30, 45, 60]


def load(path: Path) -> list[tuple[float, float, float]]:
    out = []
    with path.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                t = datetime.fromisoformat(r["ts"]).timestamp()
                db, da, mb, ma = (float(r[k]) for k in ("dom_bid", "dom_ask", "mku_bid", "mku_ask"))
            except (ValueError, KeyError):
                continue
            if da >= db > 0 and ma >= mb > 0:
                out.append((t, (db + da) / 2, 1000 / ((mb + ma) / 2)))
    return out


def to_grid(rows: list[tuple[float, float, float]]) -> list[tuple[float, float]]:
    """1초 격자: 각 초에 그 시각까지 받은 마지막 값."""
    t0, t1 = math.ceil(rows[0][0]), int(rows[-1][0])
    out, j = [], 0
    for s in range(t0, t1 + 1):
        while j + 1 < len(rows) and rows[j + 1][0] <= s:
            j += 1
        out.append((rows[j][1], rows[j][2]))
    return out


def follow(g: list[tuple[float, float]], lead: int, h: int) -> float:
    """lead 의 1초 변화 1원당, 직전부터 h초 뒤까지 상대 가격 변화(회귀 기울기, 절편 없음)."""
    lag = 1 - lead
    num = den = 0.0
    for i in range(1, len(g) - h):
        x = g[i][lead] - g[i - 1][lead]
        y = g[i + h][lag] - g[i - 1][lag]
        num += x * y
        den += x * x
    return num / den if den else float("nan")


def half_time(curve: dict[int, float]) -> int | None:
    return next((h for h in HORIZONS if curve[h] >= 0.5), None)


def rounding_control(g: list[tuple[float, float]]) -> dict[int, float]:
    """대조: 국내 가격을 같은 순간 MKU 틱(0.0001)으로만 반올림한 가짜 MKU — 늦음이 없으면 따라온 비율이 어떻게 보이나."""
    syn = []
    for d, _ in g:
        b = math.floor(1000 / d / 0.0001) * 0.0001
        syn.append((d, 1000 / (b + 0.00005)))
    return {h: round(follow(syn, 0, h), 2) for h in (0, 1, 2, 5, 10)}


def main() -> None:
    res: dict[str, dict] = {}
    for run, label in RUNS.items():
        g = to_grid(load(ROOT / "results" / run / "quotes.csv"))
        moves = {"dom": sum(1 for i in range(1, len(g)) if abs(g[i][0] - g[i - 1][0]) > 1e-9),
                 "mku": sum(1 for i in range(1, len(g)) if abs(g[i][1] - g[i - 1][1]) > 1e-9)}
        dom_lead = {h: round(follow(g, 0, h), 2) for h in HORIZONS}
        mku_lead = {h: round(follow(g, 1, h), 2) for h in HORIZONS}
        res[run] = {"label": label, "seconds": len(g), "price_moves": moves, "mku_follows_dom": dom_lead,
                    "dom_follows_mku": mku_lead, "half_time_mku_follows_dom_s": half_time(dom_lead),
                    "half_time_dom_follows_mku_s": half_time(mku_lead),
                    "control_rounding_only": rounding_control(g)}
    out = ROOT / "results"
    (out / "leadlag_measure.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    md = ["# 국내 미국달러 F ↔ SGX 미니 원달러: 누가 먼저 움직이나 (기록된 시세, 주문 없음)", "",
          "따라온 비율 = 한쪽이 1초 동안 1원 움직였을 때 다른 쪽이 h초 안에 같은 방향으로 따라온 비율(1.0 = 다 따라옴).", "",
          "| 기록 | 길이 | 가격 바뀐 초(국내 / MKU) | 방향 | " + " | ".join(f"{h}초" for h in HORIZONS) + " | 절반 따라온 시간 |",
          "|---|---|---|---|" + "---|" * len(HORIZONS) + "---|"]
    for run, r in res.items():
        for name, key, ht in (("국내 → MKU", "mku_follows_dom", "half_time_mku_follows_dom_s"),
                              ("MKU → 국내", "dom_follows_mku", "half_time_dom_follows_mku_s")):
            md.append(f"| {r['label']} | {r['seconds']}초 | {r['price_moves']['dom']} / {r['price_moves']['mku']} | {name} | "
                      + " | ".join(f"{r[key][h]:.2f}" for h in HORIZONS)
                      + f" | {str(r[ht]) + '초' if r[ht] is not None else '60초 안에 안 됨'} |")
    c = next(iter(res.values()))["control_rounding_only"]
    md += ["", f"대조(60분 기록): 국내 가격을 같은 순간 MKU 틱으로만 반올림한 가짜 MKU 는 0·1·2·5·10초에 "
           f"{' · '.join(f'{v:.2f}' for v in c.values())} → 틱이 굵은 것만으로는 늦음이 생기지 않는다."]
    md += ["", "해석 주의: 1초 간격 조회(1초보다 짧은 시차는 안 보임) · "
           "모의서버 시세 전달 지연과 실제 거래소 시차를 구분할 수 없음 · 표본은 하루 오전 약 92분."]
    (out / "leadlag_measure.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
