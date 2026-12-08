"""연결 규격 시간 규칙의 근거 그림. 사용: python tools/fig_rules_evidence.py ../../week04/results ../figures/rules_evidence.png  (week07/trading_engine 에서)
4주차 모의 실행 기록(week04/results/pair_paper_2026111*)으로 만듭니다."""
import csv, glob, sys, random
from datetime import datetime
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

root, out = sys.argv[1], sys.argv[2]
for f in font_manager.findSystemFonts():
    if "NotoSansCJK" in f and "Regular" in f:
        font_manager.fontManager.addfont(f)
plt.rcParams["font.family"] = "Noto Sans CJK KR"
plt.rcParams["axes.unicode_minus"] = False

order, hist, accept, fill = [], [], [], []
for d in sorted(glob.glob(root + "/pair_paper_2026111*")):
    for r in csv.DictReader(open(d + "/api_calls.csv", encoding="utf-8-sig")):
        if r["error_code"] or not r["latency_ms"]:
            continue
        if r["api"] == "domestic_order": order.append(float(r["latency_ms"]) / 1000)
        if r["api"] == "domestic_order-history": hist.append(float(r["latency_ms"]) / 1000)
    legs = list(csv.DictReader(open(d + "/pair_legs.csv", encoding="utf-8-sig")))
    sent = {r["ord_no"].lstrip("0"): r["sent_ts"] for r in legs}
    fill += [float(r["latency_ms"]) / 1000 for r in legs if r["latency_ms"]]
    try:
        first = {}
        for r in csv.DictReader(open(d + "/ws_orders.csv", encoding="utf-8-sig")):
            no = r["ord_no"].lstrip("0")
            if r.get("ord_sts") in ("1", "3") and no not in first:
                first[no] = r["recv_ts"]
        accept += [(datetime.fromisoformat(t) - datetime.fromisoformat(sent[n])).total_seconds()
                   for n, t in first.items() if n in sent]
    except FileNotFoundError:
        pass

rows = [("주문 API 응답", order), ("전송 → 접수 통보", accept), ("체결 확인", fill), ("주문내역 조회 응답", hist)]
INK, INK2, GRID, MARK = "#191919", "#666666", "#e6e6e6", "#257de0"
fig, ax = plt.subplots(figsize=(9, 3.6), dpi=200)
random.seed(1)
for i, (name, xs) in enumerate(rows):
    y = len(rows) - 1 - i
    ax.scatter(xs, [y + random.uniform(-0.18, 0.18) for _ in xs], s=14, color=MARK, alpha=0.55,
               edgecolors="white", linewidths=0.4, zorder=3)
    m = max(xs)
    ax.annotate(f"최대 {m*1000:,.0f}ms", (m, y), xytext=(6, 8), textcoords="offset points",
                fontsize=8, color=INK2)
ax.set_yticks(range(len(rows)))
ax.set_yticklabels([f"{n}  (n={len(x)})" for n, x in reversed(rows)], fontsize=9, color=INK)
for x, label in ((1.5, "첫 조회 1.5초"), (2.5, "주문 응답 대기 2.5초")):
    ax.axvline(x, color=INK2, lw=1, ls=(0, (4, 3)), zorder=2)
    ax.text(x + 0.04, len(rows) - 0.45, label, fontsize=8.5, color=INK, ha="left", va="bottom")
ax.set_xlim(0, 3.2)
ax.set_ylim(-0.7, len(rows) - 0.1)
ax.set_xlabel("주문 전송(또는 호출) 후 경과 시간 (초)", fontsize=9, color=INK2)
ax.grid(axis="x", color=GRID, lw=0.8)
for s in ("top", "right", "left"):
    ax.spines[s].set_visible(False)
ax.spines["bottom"].set_color(GRID)
ax.tick_params(colors=INK2, length=0)
ax.set_title("4주차 모의 실행 7회(11/10~11/13)의 실제 응답 시간과 연결 규격의 시간 규칙", fontsize=10.5, color=INK, loc="left", pad=22)
ax.text(0, 1.035, "점 하나 = 호출·주문 하나.  체결 대기 8초와 해소 한도 12초는 이 범위 밖(오른쪽)에 있음",
        transform=ax.transAxes, fontsize=8, color=INK2)
fig.tight_layout()
fig.savefig(out, facecolor="white")
print(len(order), len(accept), len(fill), len(hist), max(order), max(accept), max(fill), max(hist))
