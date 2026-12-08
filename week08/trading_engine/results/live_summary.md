실제 모의서버 실행 12회 · 끝 잔고 0 12/12회

- 왕복(진입→청산) 7회 — 진입·청산 모두 COMPLETE·잔고 0 7회
- 미체결 취소·되돌리기 확인 5회 — 진입이 COMPLETE 가 아니라 청산 없이 끝남(의도한 시험)
- API 오류 1건 (live_20261208_114859 overseas:cancel 7043)

| 실행 | 계좌 | 진입 | 청산 | 한쪽 노출(진입/청산) | 끝 잔고 0 | 체결 확인 | 비고 |
|---|---|:---:|:---:|---|:---:|---|---|
| live_20261208_100512 | domestic | COMPLETE | COMPLETE | 280ms / 314ms | ✓ | ws |  |
| live_20261208_100552 | domestic+overseas | COMPLETE | COMPLETE | 583ms / 504ms | ✓ | ws |  |
| live_20261208_103409 | domestic+overseas | COMPLETE | COMPLETE | 638ms / 524ms | ✓ | ws |  |
| live_20261208_103426 | domestic+overseas | COMPLETE | COMPLETE | 551ms / 549ms | ✓ | ws |  |
| live_20261208_103442 | domestic+overseas | COMPLETE | COMPLETE | 576ms / 554ms | ✓ | ws |  |
| live_20261208_103459 | domestic+overseas | COMPLETE | COMPLETE | 582ms / 674ms | ✓ | ws |  |
| live_20261208_103515 | domestic+overseas | COMPLETE | COMPLETE | 629ms / 544ms | ✓ | ws |  |
| live_20261208_111312 | domestic | ABORTED | – | – | ✓ | rest | 체결 없이 끝남 (dom1_A116C000: CANCELED) |
| live_20261208_111351 | overseas | BROKEN | – | – | ✓ | rest | 결과를 확인할 수 없는 다리 — 추측하지 않고 안전한 중단 |
| live_20261208_114859 | overseas | BROKEN | – | – | ✓ | rest | 결과를 확인할 수 없는 다리 — 추측하지 않고 안전한 중단 |
| live_20261208_123321 | overseas | ABORTED | – | – | ✓ | rest | 체결 없이 끝남 (ove1_SFCZ26: CANCELED) |
| live_20261208_123447 | domestic+overseas | UNWOUND | – | 되돌리기까지 10,068ms | ✓ | rest, ws | 체결된 다리를 되돌려 노출 0 (자동 복구) |

왕복의 한쪽 노출(두 다리가 모두 체결된 거래, 첫 체결 → 마지막 체결)

| 계좌 조합 | 한쪽 노출 n | 평균 | 최대 |
|---|---|---|---|
| domestic | 2 | 297ms | 314ms |
| domestic+overseas | 12 | 576ms | 674ms |

주문 시간(규칙 값 재확인 — 4주차 국내 기록으로 정한 값이 오늘 국내·해외 실행에서도 맞는지)

| 계좌 | 구간 | n | 중앙값 | 최대 | 규칙 |
|---|---|---|---|---|---|
| domestic | 전송 → 주문 응답 | 31 | 74ms | 137ms | 응답 대기 2.5초 |
| domestic | 전송 → 접수 통보 | 31 | 91ms | 148ms | 첫 조회 1.5초 |
| domestic | 전송 → 전량 체결 통보 | 30 | 146ms | 202ms | 체결 대기 8초 |
| overseas | 전송 → 주문 응답 | 16 | 101ms | 118ms | 응답 대기 2.5초 |
| overseas | 전송 → 접수 통보 | 16 | 126ms | 141ms | 첫 조회 1.5초 |
| overseas | 전송 → 전량 체결 통보 | 12 | 202ms | 216ms | 체결 대기 8초 |

| API | 호출 수 | 중앙값 | p95 | 최대 |
|---|---|---|---|---|
| domestic:cancel | 1 | 78.5ms | 78.5ms | 78.5ms |
| domestic:open-interest | 34 | 75.2ms | 83.1ms | 86.2ms |
| domestic:order | 31 | 73.9ms | 79.7ms | 136.8ms |
| domestic:order-history | 38 | 89.0ms | 109.8ms | 142.8ms |
| domestic:token | 9 | 176.6ms | 249.3ms | 249.3ms |
| overseas:cancel | 3 | 73.6ms | 81.9ms | 81.9ms |
| overseas:open-interest | 34 | 72.5ms | 77.4ms | 85.5ms |
| overseas:order | 16 | 100.3ms | 105.5ms | 108.5ms |
| overseas:order-history | 66 | 83.1ms | 108.3ms | 156.2ms |
| overseas:token | 10 | 181.7ms | 270.3ms | 270.3ms |
