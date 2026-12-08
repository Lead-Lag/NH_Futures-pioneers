| 사례 | 4주차 실행기 | 새 엔진(공용 계좌) | 새 엔진(전용 계좌) | 서버 최종 포지션 (4주차 / 공용 / 전용) |
|---|:---:|:---:|:---:|---|
| normal_round_trip | PASS | PASS | PASS | {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |
| accepted_response_lost | PASS | PASS | PASS | {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |
| late_visible | FAIL | PASS | PASS | {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |
| clock_skew | FAIL | PASS | PASS | {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |
| other_order | FAIL | FAIL | FAIL | {'A506C000': 0, 'A116C000': 0} / {'A506C000': -1, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |
| cancel_fill_race | PASS | PASS | PASS | {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |
| second_leg_rejected_restore | PASS | PASS | PASS | {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |

판정 항목별 결과(FAIL 만)

- late_visible · week04: plan_exercised
- clock_skew · week04: plan_exercised
- other_order · week04: plan_exercised, entry_budget
- other_order · engine: plan_exercised, entry_budget, goal_position
- other_order · engine_dedicated: plan_exercised, entry_budget
