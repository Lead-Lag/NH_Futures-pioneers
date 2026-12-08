실제 모의서버 왕복 12회 · 진입·청산 모두 완료하고 잔고 0으로 끝난 회차 7회 · API 오류 1건

| 실행 | 계좌 | 진입 | 청산 | 한쪽 노출(진입/청산) | 끝 잔고 0 | 체결 확인 |
|---|---|:---:|:---:|---|:---:|---|
| live_20261208_100512 | domestic | COMPLETE | COMPLETE | 280ms / 314ms | ✓ | ws |
| live_20261208_100552 | domestic+overseas | COMPLETE | COMPLETE | 583ms / 504ms | ✓ | ws |
| live_20261208_103409 | domestic+overseas | COMPLETE | COMPLETE | 638ms / 524ms | ✓ | ws |
| live_20261208_103426 | domestic+overseas | COMPLETE | COMPLETE | 551ms / 549ms | ✓ | ws |
| live_20261208_103442 | domestic+overseas | COMPLETE | COMPLETE | 576ms / 554ms | ✓ | ws |
| live_20261208_103459 | domestic+overseas | COMPLETE | COMPLETE | 582ms / 674ms | ✓ | ws |
| live_20261208_103515 | domestic+overseas | COMPLETE | COMPLETE | 629ms / 544ms | ✓ | ws |
| live_20261208_111312 | domestic | ABORTED |  | Nonems / Nonems | ✓ | rest |
| live_20261208_111351 | overseas | BROKEN |  | Nonems / Nonems | ✓ | rest |
| live_20261208_114859 | overseas | BROKEN |  | Nonems / Nonems | ✓ | rest |
| live_20261208_123321 | overseas | ABORTED |  | Nonems / Nonems | ✓ | rest |
| live_20261208_123447 | domestic+overseas | UNWOUND |  | Nonems / Nonems | ✓ | rest, ws |

| 계좌 조합 | 한쪽 노출 n | 평균 | 최대 |
|---|---|---|---|
| domestic | 2 | 297ms | 314ms |
| domestic+overseas | 12 | 576ms | 674ms |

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
