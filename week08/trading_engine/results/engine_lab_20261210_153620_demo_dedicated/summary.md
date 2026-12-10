# 시험 서버 9사례 · 데모 전략 묶음(해외 MKUZ26 매도 1 → 국내 A756C000 매도 2) · 엔진 전용 계좌

장애는 첫 다리(해외)에 건다. cancel_fill_race · second_leg_rejected_restore 는 둘째 다리(국내).

| 사례 | 판정 | 장애 발생 | 엔진 | 서버 최종 포지션 |
|---|:---:|:---:|---|---|
| normal_round_trip | PASS | 아니오 | COMPLETE → COMPLETE | {'OVS::MKUZ26': 0, 'DOM::A756C000': 0} |
| accepted_response_lost | PASS | 예 | COMPLETE → COMPLETE | {'OVS::MKUZ26': 0, 'DOM::A756C000': 0} |
| cancel_fill_race | PASS | 예 | COMPLETE → COMPLETE | {'OVS::MKUZ26': 0, 'DOM::A756C000': 0} |
| second_leg_rejected_restore | PASS | 예 | UNWOUND | {'OVS::MKUZ26': 0, 'DOM::A756C000': 0} |
| history_visibility_delayed | PASS | 예 | COMPLETE → COMPLETE | {'OVS::MKUZ26': 0, 'DOM::A756C000': 0} |
| timestamp_boundary | PASS | 예 | COMPLETE → COMPLETE | {'OVS::MKUZ26': 0, 'DOM::A756C000': 0} |
| ambiguous_order_candidates | PASS | 예 | COMPLETE → COMPLETE | {'OVS::MKUZ26': 0, 'DOM::A756C000': 0} |
| acceptance_delayed | PASS | 예 | COMPLETE → COMPLETE | {'OVS::MKUZ26': 0, 'DOM::A756C000': 0} |
| request_lost_before_acceptance | PASS | 예 | BROKEN | {'OVS::MKUZ26': 0, 'DOM::A756C000': 0} |
