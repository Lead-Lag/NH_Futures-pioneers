실제 모의서버 실행 32회 · 끝 잔고 0 32/32회

- 왕복(진입→청산) 17회 — 진입·청산 모두 COMPLETE·잔고 0 17회
- 미체결 취소·되돌리기 확인 15회 — 진입이 COMPLETE 가 아니라 청산 없이 끝남(의도한 시험)
- API 오류 11건 (live_20261208_114859 overseas:cancel 7043; live_20261209_094947 overseas:order 7027; live_20261209_094958 overseas:order 7027; live_20261209_095009 overseas:order 7027; live_20261209_095020 overseas:order 7027; live_20261209_095031 overseas:order 7027; live_20261209_095043 overseas:order 7027; live_20261209_095054 overseas:order 7027; live_20261209_095105 overseas:order 7027; live_20261209_095116 overseas:order 7027; live_20261209_095128 overseas:order 7027)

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
| live_20261209_094947 | domestic+overseas | UNWOUND | – | 되돌리기까지 884ms | ✓ | ws | 체결된 다리를 되돌려 노출 0 (자동 복구) |
| live_20261209_094958 | domestic+overseas | UNWOUND | – | 되돌리기까지 1,078ms | ✓ | ws | 체결된 다리를 되돌려 노출 0 (자동 복구) |
| live_20261209_095009 | domestic+overseas | UNWOUND | – | 되돌리기까지 1,268ms | ✓ | ws | 체결된 다리를 되돌려 노출 0 (자동 복구) |
| live_20261209_095020 | domestic+overseas | UNWOUND | – | 되돌리기까지 1,349ms | ✓ | ws | 체결된 다리를 되돌려 노출 0 (자동 복구) |
| live_20261209_095031 | domestic+overseas | UNWOUND | – | 되돌리기까지 1,369ms | ✓ | ws | 체결된 다리를 되돌려 노출 0 (자동 복구) |
| live_20261209_095043 | domestic+overseas | UNWOUND | – | 되돌리기까지 1,347ms | ✓ | ws | 체결된 다리를 되돌려 노출 0 (자동 복구) |
| live_20261209_095054 | domestic+overseas | UNWOUND | – | 되돌리기까지 1,329ms | ✓ | ws | 체결된 다리를 되돌려 노출 0 (자동 복구) |
| live_20261209_095105 | domestic+overseas | UNWOUND | – | 되돌리기까지 985ms | ✓ | ws | 체결된 다리를 되돌려 노출 0 (자동 복구) |
| live_20261209_095116 | domestic+overseas | UNWOUND | – | 되돌리기까지 1,008ms | ✓ | ws | 체결된 다리를 되돌려 노출 0 (자동 복구) |
| live_20261209_095128 | domestic+overseas | UNWOUND | – | 되돌리기까지 991ms | ✓ | ws | 체결된 다리를 되돌려 노출 0 (자동 복구) |
| live_20261209_104611 | domestic+overseas | COMPLETE | COMPLETE | 672ms / 910ms | ✓ | ws |  |
| live_20261209_104627 | domestic+overseas | COMPLETE | COMPLETE | 648ms / 551ms | ✓ | ws |  |
| live_20261209_104644 | domestic+overseas | COMPLETE | COMPLETE | 649ms / 564ms | ✓ | ws |  |
| live_20261209_104700 | domestic+overseas | COMPLETE | COMPLETE | 696ms / 567ms | ✓ | ws |  |
| live_20261209_104716 | domestic+overseas | COMPLETE | COMPLETE | 710ms / 782ms | ✓ | ws |  |
| live_20261209_104733 | domestic+overseas | COMPLETE | COMPLETE | 710ms / 586ms | ✓ | ws |  |
| live_20261209_104750 | domestic+overseas | COMPLETE | COMPLETE | 669ms / 587ms | ✓ | ws |  |
| live_20261209_104806 | domestic+overseas | COMPLETE | COMPLETE | 772ms / 530ms | ✓ | ws |  |
| live_20261209_104822 | domestic+overseas | COMPLETE | COMPLETE | 724ms / 578ms | ✓ | ws |  |
| live_20261209_104839 | domestic+overseas | COMPLETE | COMPLETE | 619ms / 582ms | ✓ | ws |  |

왕복의 한쪽 노출(두 다리가 모두 체결된 거래, 첫 체결 → 마지막 체결)

| 계좌 조합 | 한쪽 노출 n | 평균 | 최대 |
|---|---|---|---|
| domestic | 2 | 297ms | 314ms |
| domestic+overseas | 32 | 625ms | 910ms |

주문 시간(규칙 값 재확인 — 4주차 국내 기록으로 정한 값이 오늘 국내·해외 실행에서도 맞는지)

| 계좌 | 구간 | n | 중앙값 | 최대 | 규칙 |
|---|---|---|---|---|---|
| domestic | 전송 → 주문 응답 | 111 | 80ms | 275ms | 응답 대기 2.5초 |
| domestic | 전송 → 접수 통보 | 111 | 96ms | 290ms | 첫 조회 1.5초 |
| domestic | 전송 → 전량 체결 통보 | 110 | 149ms | 531ms | 체결 대기 8초 |
| overseas | 전송 → 주문 응답 | 46 | 107ms | 289ms | 응답 대기 2.5초 |
| overseas | 전송 → 접수 통보 | 36 | 128ms | 194ms | 첫 조회 1.5초 |
| overseas | 전송 → 전량 체결 통보 | 32 | 206ms | 273ms | 체결 대기 8초 |

| API | 호출 수 | 중앙값 | p95 | 최대 |
|---|---|---|---|---|
| domestic:cancel | 1 | 78.5ms | 78.5ms | 78.5ms |
| domestic:open-interest | 104 | 79.4ms | 123.9ms | 153.6ms |
| domestic:order | 111 | 78.5ms | 136.8ms | 274.3ms |
| domestic:order-history | 118 | 108.7ms | 167.2ms | 320.5ms |
| domestic:token | 29 | 176.6ms | 326.2ms | 334.3ms |
| overseas:cancel | 3 | 73.6ms | 81.9ms | 81.9ms |
| overseas:open-interest | 104 | 75.0ms | 116.4ms | 137.9ms |
| overseas:order | 36 | 102.2ms | 153.4ms | 169.0ms |
| overseas:order-history | 86 | 83.3ms | 106.9ms | 156.2ms |
| overseas:token | 30 | 181.7ms | 321.6ms | 331.9ms |
