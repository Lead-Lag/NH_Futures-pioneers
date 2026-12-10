| 사례 | 4주차 실행기 | 새 엔진(공용 계좌) | 새 엔진(전용 계좌) | 서버 최종 포지션 (4주차 / 공용 / 전용) |
|---|:---:|:---:|:---:|---|
| normal_round_trip | PASS | PASS | PASS | {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |
| accepted_response_lost | PASS | PASS | PASS | {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |
| cancel_fill_race | PASS | PASS | PASS | {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |
| second_leg_rejected_restore | PASS | PASS | PASS | {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |
| history_visibility_delayed | FAIL | PASS | PASS | {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |
| timestamp_boundary | FAIL | PASS | PASS | {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |
| ambiguous_order_candidates | FAIL | PASS | PASS | {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |
| acceptance_delayed | PASS | PASS | PASS | {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |
| request_lost_before_acceptance | PASS | PASS | PASS | {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} / {'A506C000': 0, 'A116C000': 0} |

판정 항목별 결과(FAIL 만)

- history_visibility_delayed · week04: plan_exercised
- timestamp_boundary · week04: plan_exercised
- ambiguous_order_candidates · week04: plan_exercised, external_orders_preserved
