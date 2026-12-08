"""8주차 계획 일정표 그림. 사용: python tools/fig_plan.py ../figures/plan_week08.png  (week07/trading_engine 에서)"""
import sys
from datetime import date, timedelta
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import FancyBboxPatch

for f in font_manager.findSystemFonts():
    if "NotoSansCJK" in f and ("Regular" in f or "Bold" in f):
        font_manager.fontManager.addfont(f)
plt.rcParams["font.family"] = "Noto Sans CJK KR"

INK, INK2, GRID, SURF = "#191919", "#666666", "#e6e6e6", "#ffffff"
COL = {"코드": "#257de0", "실제 모의서버": "#f47230", "시험 서버 (팀원과)": "#00b894", "마무리": "#6a4ce2"}
D0 = date(2026, 12, 5)
days = [D0 + timedelta(i) for i in range(6)]
WD = "월화수목금토일"
# (구역, 할 일, 시작 일 index, 일수, 강조 메모)
tasks = [
    ("코드", "해외 연결 · 실제 실행 스크립트", 0, 2, ""),
    ("코드", "관제 화면", 3, 2, ""),
    ("실제 모의서버", "국내 실제 실행 (삼성·하이닉스)", 2, 1, "08:45~15:45"),
    ("실제 모의서버", "국내 + 해외 묶은 실제 실행", 3, 1, "10:00~15:45"),
    ("시험 서버 (팀원과)", "해외 경로 · 차이를 드러내는 사례 합의", 0, 2, ""),
    ("시험 서버 (팀원과)", "통합 시험 (4주차 vs 새 엔진)", 2, 1, ""),
    ("마무리", "데모 전략 해소 한도 재계산 · 해외 체결 재실측", 3, 1, ""),
    ("마무리", "8주차 README · 발표자료", 4, 2, "12/10 23:59 제출"),
]
fig, ax = plt.subplots(figsize=(12, 6.4), dpi=200)
n = len(tasks)
# 주말 음영
for i, d in enumerate(days):
    if d.weekday() >= 5:
        ax.axvspan(i, i + 1, color="#f4f4f4", zorder=0)
for i in range(7):
    ax.axvline(i, color=GRID, lw=1, zorder=1)
prev = None
for r, (sec, name, s, ln, memo) in enumerate(tasks):
    y = n - 1 - r
    c = COL[sec]
    ax.add_patch(FancyBboxPatch((s + 0.06, y - 0.32), ln - 0.12, 0.64,
                                boxstyle="round,pad=0,rounding_size=0.08", fc=c, ec="none", zorder=3))
    if ln >= 2:   # 막대 안에 이름
        ax.text(s + 0.14, y, name, va="center", ha="left", fontsize=11.5, color="white", fontweight="bold", zorder=4)
    else:         # 하루짜리는 막대가 짧아 이름을 오른쪽 밖에
        ax.text(s + ln + 0.06, y, name, va="center", ha="left", fontsize=11.5, color=INK, fontweight="bold", zorder=4)
    if memo:
        ax.text(s + 0.1, y - 0.5, memo, va="center", ha="left", fontsize=9.5, color=INK2, zorder=4)
    if sec != prev:
        ax.text(-0.12, y + 0.02, sec, va="center", ha="right", fontsize=11.5, color=INK, fontweight="bold")
        if prev is not None:
            ax.axhline(y + 0.62, color=GRID, lw=1, zorder=1)
        prev = sec
ax.set_xlim(0, 6)
ax.set_ylim(-0.9, n - 0.3)
ax.set_xticks([i + 0.5 for i in range(6)])
ax.set_xticklabels([f"{d.month}/{d.day} ({WD[d.weekday()]})" for d in days], fontsize=11.5, color=INK)
ax.xaxis.tick_top()
ax.set_yticks([])
for s in ax.spines.values():
    s.set_visible(False)
ax.tick_params(length=0, pad=8)
ax.set_title("8주차 계획 (12/5 ~ 12/10)   ·   회색 = 주말(시장 휴장)   ·   주황 = 실제 NH 모의서버 실행",
             fontsize=12.5, color=INK, loc="left", pad=34)
fig.subplots_adjust(left=0.17, right=0.98, top=0.86, bottom=0.04)
fig.savefig(sys.argv[1], facecolor=SURF)
