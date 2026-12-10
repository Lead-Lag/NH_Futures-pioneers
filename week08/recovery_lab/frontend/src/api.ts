// [읽기 안내: 브라우저와 로컬 관리 서버 사이의 자료형·통신]
// 아래 interface는 TypeScript가 개발 중 확인하는 자료형이며 파일·DB 테이블을 만들지 않는다.
// RunInput은 서버로 보내는 사용자 선언, RunView/Check/LabEvent는 서버에서 읽는 결과다.
// request는 /api 관리 경로만 호출한다. 사용자 프로그램의 /trade 주문 요청과 구분한다.
// backend/app/main.py의 라우트와 맞춰 읽으면 JSON의 출입 방향이 보인다.
// cases/*.yaml에서 온 사례 설명·입력 제약이다. 종목·시세·잔고 정보는 아니다.
// 필드 바로 위의 /** ... */는 편집기에서 마우스를 올렸을 때도 표시되는 설명이다.
// 필드명의 ?는 생략 가능, | null은 필드는 있지만 값이 아직 없을 수 있음을 뜻한다.
// unknown은 값을 읽기 전에 형태 확인이 필요하다는 타입이다. 서버가 임의로 추론한다는 뜻은 아니다.
// 아래 자료형은 개발 중 확인용이다. 실제 응답 JSON의 모든 값·추가 필드를 런타임에 검사하지는 않는다.
/** 보관된 NH 마스터에서 읽은 단일 선물 정보. 현재 거래 가능 여부·시세는 아니다. */
export interface MasterInstrument {
  /** 보관 목록의 식별자. 주문번호나 시험 ID와 다르다. */
  id: string;
  /** 마스터가 속한 요청 시장. 선택할 때만 시험 입력에 반영한다. */
  market: "domestic" | "overseas";
  /** 주문에 사용할 원본 종목 코드. */
  symbol: string;
  /** 원본 한글 종목명. */
  name: string;
  /** 원본 영문 종목명. */
  english_name: string;
  /** 해외 요청용 거래소 코드 원문. 국내는 빈 문자열이다. */
  exchange: string;
  /** 파일 분류. 옵션·스프레드는 이 목록에서 제외한다. */
  category: string;
  /** 해외 tsiz 원문. 국내 소수점 정보로 추정하지 않아 null일 수 있다. */
  tick_size: string | null;
  /** 국내 ctrt_size 원문. 해외 틱가치로 추정하지 않아 null일 수 있다. */
  multiplier: string | null;
  /** 만기 관련 원문. YYYYMM 또는 YYYYMMDD를 그대로 표시한다. */
  expiry_raw: string;
  /** 만기 필드 의미의 한계. 최종 거래일로 자동 대입하지 않는다. */
  expiry_information: string;
  /** 실시간 요청 코드. 주문 코드와 다른 경우 별도로 표시한다. */
  realtime_symbol: string;
}

/** 로컬 보관 마스터 검색 결과. 수동 종목 등록을 제한하는 허용 목록이 아니다. */
export interface MasterSearchResult {
  /** 이번 검색 페이지. 선택 전에는 시험에 등록되지 않는다. */
  items: MasterInstrument[];
  /** 국내·해외 보관 종목 총수. */
  total: number;
  /** 검색어·시장 필터에 맞는 종목 수. */
  matched: number;
  /** 현재 페이지 시작 위치. */
  offset: number;
  /** 페이지의 최대 종목 수. */
  limit: number;
  /** 파일 해시·변경시각 등 출처. 파일 변경일은 시장 자료 기준일이 아니다. */
  snapshot: Record<string, unknown>;
}

export interface LabCase {
  /** 도구가 정의한 사례 ID. 사용자가 선택하면 RunInput.case_id로 보낸다. */
  id: string;
  /** 사례 자체의 표시 이름. 사용자가 붙이는 개별 시험 제목(RunInput.title)과 다르다. */
  title: string;
  /** 이 사례가 시험하는 상황에 대한 설명. 이 문장을 해석해 장애 코드를 생성하지는 않는다. */
  description: string;
  /** 필요한 진입 선언 개수에 관한 사례 메타데이터. 실제 허용 개수는 min/max와 백엔드 검증도 확인한다. */
  required_intents?: unknown;
  /** 이 사례에서 허용하는 진입 선언(intents) 개수의 하한. 실제 체결 건수의 하한은 아니다. */
  min_intents?: number;
  /** 진입 선언 개수의 상한. 이 값만 늘려도 서버의 지원 종목 수·주문 처리가 확장되지는 않는다. */
  max_intents?: number;
  /** 선택할 수 있는 최종 목표 목록. 초기 포지션 복원 또는 선언한 포지션 보유를 허용한다. */
  allowed_goals?: ("restore_initial" | "hold_declared")[];
  /** YAML의 장애 종류·발동 조건 등 메타데이터. 실제 주입 동작은 백엔드 domain.py에 구현돼 있다. */
  fault?: unknown;
  /** YAML에 적힌 검사 ID 목록. 현재 checks.py가 이 배열을 순회해 검사를 자동 생성하는 방식은 아니다. */
  checks?: unknown;
  /** 사례의 전제와 주의 사항. 종목·시세 등 사용자의 실행 입력을 대신하지 않는다. */
  notes?: unknown;
}

// 사용자가 시험에 등록한 가상 종목 자료. 실제 거래소 마스터를 조회한 값이라는 보장은 없다.
export interface Instrument {
  /** 사용자가 정한 시험 계좌 식별자. 실제 계좌번호가 아니며 토큰의 계좌 범위를 나눈다. */
  account_id?: string;
  /** 국내/해외 NH 요청 형식 선택. 종목명에서 추론하지 않는다. */
  market?: "domestic" | "overseas";
  /** 해외 조회용 거래소 코드. 직접 입력하거나 보관 마스터에서 명시적으로 선택한다. */
  exchange?: string;
  /** 서버 정규화 후의 계좌·종목 복합 키. 레거시 default 계좌는 종목 코드만 사용한다. */
  key?: string;
  /** 사용자가 등록한 시험 종목 코드. Intent.symbol과 실제 수신 요청의 종목을 연결하는 기준이다. */
  symbol: string;
  /** 사용자가 입력한 종목 이름. 실제 상품 마스터로 확인한 명칭이라는 뜻은 아니다. */
  name: string;
  /** 가격이 움직이는 최소 단위(틱). 서버가 입력 가격의 틱 정렬을 검사할 때 사용한다. */
  tick_size: number;
  /** 사용자가 선언한 계약 승수. 모의 상품 정보 응답에 쓰며, 현재 완전한 계좌 손익 계산을 뜻하지 않는다. */
  multiplier: number;
  /** 시험용 고정 현재가. 실제 NH 서버에서 받은 실시간 가격이 아니다. */
  last: number;
  /** 시험용 고정 최우선 매수호가. 시뮬레이터의 매도 체결 가격 기준으로 사용한다. */
  bid: number;
  /** 시험용 고정 최우선 매도호가. 시뮬레이터의 매수 체결 가격 기준으로 사용한다. */
  ask: number;
  /** 한 번의 주문에 허용할 고정 수량 상한. 주문 때마다 줄어드는 실제 계좌의 주문 가능 수량은 아니다. */
  orderable_quantity: number;
  /** 선택한 최종 거래일(YYYY-MM-DD). 생략 시 현재가 응답의 날짜·잔존일수는 빈 값이며, 만기 판정 규칙은 아니다. */
  last_trade_date?: string | null;
  /** 시험 시작 시 보유 수량(매수 +, 매도 -). 0이 아닌 기존 보유도 입력할 수 있으며 초기값 복원은 이 수량을 기준으로 한다. */
  initial_position: number;
  /** 선택 입력인 과거 1분봉 목록. 제공한 봉만 반환하며, 생략했다고 서버가 과거 자료를 자동 수집하지 않는다. */
  bars?: Bar[];
}

// 사용자가 제공한 1분봉 한 개의 형식이다. 서버가 수집한 시장 데이터와 구분한다.
export interface Bar {
  /** 이 1분봉의 시작 시각(ISO 형식). 시간대 없는 입력은 서버가 KST로 해석한다. 마감 시각이 아니다. */
  start: string;
  /** 해당 1분 구간의 시가. 사용자가 제공한 가격이다. */
  open: number;
  /** 해당 구간의 고가. 서버는 시가·종가·저가와의 범위 관계도 검사한다. */
  high: number;
  /** 해당 구간의 저가. 시가·종가를 포함하는 가격 범위의 아래 경계다. */
  low: number;
  /** 해당 구간의 종가. 실제 거래소 자료인지 여부를 이 자료형이 보증하지는 않는다. */
  close: number;
  /** 해당 구간의 거래량. 음수가 아닌 정수로 입력하며 서버가 생성한 체결 수량과는 별개다. */
  volume: number;
}
// 서버가 비교할 예상 진입 하나: 종목·방향·수량. 실제 주문은 외부 사용자 프로그램이 보낸다.
export interface Intent {
  /** 이 진입을 보낼 시험 계좌. 같은 종목도 계좌가 다르면 별도 진입이다. */
  account_id?: string;
  /** 서버가 부여한 계좌·종목 복합 키. */
  key?: string;
  /** 예상 진입의 종목 코드. instruments에 등록한 종목 중에서 지정한다. */
  symbol: string;
  /** 예상 진입 방향. BUY는 매수, SELL은 매도이며 복구·청산 주문 방향과 구분한다. */
  side: "BUY" | "SELL";
  /** 예상 진입 수량(양의 정수). 판정의 기준이며 이 값을 입력하는 것만으로 주문이 전송되지는 않는다. */
  quantity: number;
}
// parseForm이 생성해 preview와 prepare에 보내는 본문이다.
// client_timeout_seconds는 사용자가 알려준 값이지 사용자 프로그램의 설정을 바꾸는 명령이 아니다.
/** 장애 강도·조회 노출·시각 표현의 시험 조건. 실제 시장 자료가 아니다. */
export interface FaultOptions {
  /** 원장 접수 후 주문내역에서 숨기는 초. */
  history_delay_seconds?: number;
  /** 요청 수신 뒤 실제 접수 확정까지 대기하는 초. */
  acceptance_delay_seconds?: number;
  /** 별도로 주입할 외부 후보 주문 수. */
  candidate_count?: number;
  /** 외부 후보 주문과 원주문의 표시 시각 차이(초). */
  candidate_offset_seconds?: number;
  /** 응답에 표시하는 접수 시각의 오프셋(초). 원장 순서와 관찰 마감은 바꾸지 않는다. */
  timestamp_offset_seconds?: number;
  /** 응답 표시 시각의 정밀도. 내부 단조 시계와 별개다. */
  timestamp_precision?: "seconds" | "milliseconds";
}
export interface FillStep {
  /** 선택 주문의 접수 확정 뒤 이 체결분을 반영할 지연(초). */
  after_seconds: number;
  /** 그 시점에 새로 체결할 수량. 누적 수량이 아니다. */
  quantity: number;
}
export interface RunInput {
  /** 적용할 장애 조건. 생략하면 서버의 사례 기본값을 사용한다. */
  fault_options?: FaultOptions;
  /** 선택 진입의 최초 주문에 적용할 부분체결 일정. 생략하면 기본 체결 처리다. */
  fill_schedule?: FillStep[];
  /** 다리 거절 사례에서 거절할 진입의 0부터 시작하는 번호. 기본값은 두 번째(1)다. */
  reject_intent_index?: number;
  /** 사용자가 선택한 사례 ID. 서버는 허용 목록과 cases/*.yaml에서 해당 사례의 제약을 읽는다. */
  case_id: string;
  /** 사용자가 이번 시험에 붙인 제목. 같은 사례를 여러 조건으로 실행했을 때 구별하는 이름이다. */
  title: string;
  /** 유효하게 활성화된 뒤 관찰할 시간(초, 1~300). 정상 사례는 첫 진입, 장애 사례는 첫 실제 장애부터 센다. */
  observation_seconds: number;
  /** 연결 준비(arm) 이후 필수 진입 또는 장애가 발동하기까지 기다릴 제한 시간(초). 시험 생성 시각부터 세지 않는다. */
  activation_timeout_seconds: number;
  /** 사용자가 알려 준 대상 매매 프로그램의 HTTP 응답 대기 제한(초). 이 필드가 대상 프로그램의 설정을 바꾸지는 않는다. */
  client_timeout_seconds: number;
  /** 시험 서버가 선택 주문의 응답·통보 전달을 지연할 시간(초). 응답 유실 사례에서는 client_timeout_seconds보다 길어야 한다. */
  response_delay_seconds: number;
  /** 장애 대상 진입의 배열 번호(0부터 시작). UI의 첫 번째 진입은 0이며, 거절 사례는 reject_intent_index를 별도로 사용한다. */
  target_intent_index: number;
  /** 최종 목표. restore_initial은 초기 포지션 복원, hold_declared는 초기값에 선언 진입을 반영한 포지션 보유다. */
  goal: "restore_initial" | "hold_declared";
  /** 사용자가 입력한 가상 종목·가격·초기 보유 자료. 실제 종목 마스터나 계좌에서 자동으로 채운 값은 아니다. */
  instruments: Instrument[];
  /** 이번 시험에서 예상하는 진입 목록. 서버가 수신 주문과 비교할 기준이며 사용자 프로그램에 보내는 주문 지시가 아니다. */
  intents: Intent[];
}

export interface FieldError {
  /** 잘못된 입력의 위치를 가리키는 필드 경로. 화면에서 어느 항목을 고칠지 안내하는 데 사용한다. */
  field: string;
  /** 해당 입력을 허용할 수 없는 이유와 수정 안내. 주문 실행 실패 메시지와는 구분한다. */
  message: string;
}
// 입력 검토 결과다. valid=true여도 아직 Runtime·시험 ID·원장이 생성됐다는 뜻은 아니다.
export interface Preview {
  /** 입력 검증 통과 여부. true여도 주문 성공·시험 통과 또는 시험 생성 완료를 뜻하지 않는다. */
  valid: boolean;
  /** 필드별 입력 오류 목록. 정상 입력이면 빈 배열이다. */
  errors: FieldError[];
  /** 서버가 형식·제약을 검토하고 정규화한 실행 입력. 미리보기만으로 이 값이 파일에 저장되지는 않는다. */
  resolved?: unknown;
  /** 사례·목표·진입 수·고정 시세 사용 여부 등을 정리한 입력 검토 요약. 시험 실행 후의 성적표가 아니다. */
  summary?: unknown;
}
// 개별 검사 결과. evidence_ids는 LabEvent.id와 연결해 시간표의 근거로 이동할 때 쓴다.
export interface Check {
  /** 검사 규칙의 식별자(예: entry_budget). 시험 ID나 사건 ID와 다르다. */
  id: string;
  /** 화면에 표시할 개별 검사 이름. */
  title: string;
  /** 이 검사 하나의 상태(예: PASS, FAIL, PENDING). 시험 전체 판정인 RunView.verdict와 구분한다. */
  verdict: string;
  /** 무엇을 확인했고 왜 해당 판정이 나왔는지 설명하는 서버의 메시지. */
  message: string;
  /** 판정에 사용한 LabEvent.id 목록. 성공한 체결도 포함하므로 '오류 사건 목록'이 아니다.
   * plan_exercised는 판정 경계 안의 관련 진입 체결·거절·유실 사건을 참조한다.
   * 화면은 이 근거만으로 진입 진행을 설명하며 현재 원장의 늦은 체결로 판정을 바꾸지 않는다.
   * 명시적인 빈 배열은 관련 사건 없음, 필드 생략은 근거 정보 미제공으로 구별한다. */
  evidence_ids?: string[];
}
// 서버가 기록한 사건. run_id는 시험, seq는 그 시험의 순서,
// origin은 관측/모의 원장/장애 주입의 출처 구분이고 data는 사건별 상세 내용이다.
export interface LabEvent {
  /** 서버가 만든 사건 ID(run_id:seq 형식). Check.evidence_ids가 이 값을 참조한다. */
  id: string;
  /** 이 사건이 속한 시험의 ID. 여러 시험의 기록이 섞이지 않게 구별한다. */
  run_id: string;
  /** 해당 시험 안에서 서버가 기록한 사건 순번. 주문·체결만이 아니라 HTTP·WS 사건 등도 포함한다. */
  seq: number;
  /** 서버가 이 사건을 기록한 시각(KST가 포함된 ISO 문자열). 실제 거래소 체결 시각이나 사용자 측 수신 시각은 아니다. */
  at: string;
  /** Runtime 생성 이후 흐른 시간(밀리초, 단조 시계 기준). 요청의 왕복 지연 시간이나 장애 이후 경과 시간은 아니다. */
  elapsed_ms: number;
  /** 사건 종류(예: http.request, order.filled, fault.triggered). data의 구조와 화면 표시를 구별하는 기준이다. */
  kind: string;
  /** 서버가 사건 종류로 붙인 출처 표지. observed=통신 등 관측, simulated=모의 원장 처리, injected=장애·외부 후보 주입이다. */
  origin: string;
  /** 사건 종류별 상세 내용(종목·수량·응답 등). 민감 필드는 가린 값이며 모든 사건의 구조가 동일하지는 않다. */
  data: Record<string, unknown>;
}
// 서버 시험 하나의 화면용 스냅샷이다. state는 시험 수명주기이며 사용자 프로세스 상태가 아니다.
// ledger는 현재 모의 원장, checks/verdict는 서버가 계산한 판정이다.
// 마감 후 복구가 있으면 현재 ledger와 판정 당시 상태가 다를 수 있다.
export interface Outcome {
  /** restored_initial/initial_unchanged/holding_declared/no_order_committed/unresolved_exposure 등 서버가 분류한 포지션 결과. */
  position_result: string;
  /** 미체결·접수 대기 등 주문 처리 결과. */
  order_result: string;
  /** 장애 후 접수 확정된 추가 주문이 있었는지에 관한 결과. 거절·유실 요청 유무나 내부 차단의 증명이 아니다. */
  follow_up: string;
  /** 내부 상태는 기본 경로에서 확인할 수 없으므로 unverified로 표시한다. */
  internal_state: string;
  /** 분류의 근거·해석을 설명하는 서버 문장. */
  message: string;
}
export interface Assessment {
  /** 마감·관찰 범위를 고려한 판정 설명. */
  message?: string;
  /** 판정 시각의 계좌·종목별 포지션. 관찰 중에는 현재까지, 종료 후에는 마감 시점이다. */
  positions_at_deadline?: Record<string, number>;
  /** 사용자가 선언한 최종 목표 수량. */
  target_positions?: Record<string, number>;
  /** 판정 시각에 남은 대상 주문 수. */
  open_orders_at_deadline?: number;
  /** 관찰 시간을 실제로 모두 지났는지 여부. */
  observation_complete?: boolean;
  /** PASS/FAIL과 별도로 표시할 복구·보유·미해결 결과. */
  outcome?: Outcome;
  /** 원장·요청에서 확인한 사실. 내부 코드의 실행 증명이 아니다. */
  observable_facts?: unknown;
  /** 확인할 수 없는 내부 행동·상태 설명. */
  unverified_claims?: unknown;
}
export interface ObservabilityFact {
  /** 관측 종류 식별자. */
  id: string;
  /** 화면에 표시할 사실 이름. */
  title: string;
  /** 이 종류의 통신을 하나 이상 관측했는지 여부. */
  observed: boolean;
  /** 해당 사건의 관측 개수. */
  count: number;
  /** 서버 시간표에서 확인할 근거 사건 ID. */
  evidence_ids: string[];
}
export interface UnverifiedObservation {
  /** 확인하지 못한 내부 행동의 식별자. */
  id: string;
  /** 화면에 표시할 미확인 사항. */
  title: string;
  /** 현재 기본 경로는 사용자 내부 실행을 검증하지 않는다. */
  status: "unverified";
}
export interface Observability {
  /** HTTP·조회·구독·송신 시도 등 서버 관측 사실. */
  facts: ObservabilityFact[];
  /** 대상 내부에서의 수신·판단·차단·종료는 별도로 확인하지 못했음을 표시한다. */
  unverified: UnverifiedObservation[];
  /** 관측 범위 설명. */
  scope: string;
}
export interface RunView {
  /** 현재 원장과 구분되는 마감 판정·복구 결과. */
  assessment?: Assessment;
  /** 서버가 관측한 통신과 내부 미확인 사항을 나눈 결과. */
  observability?: Observability;
  /** 서버가 생성한 이번 시험의 고유 ID. 기록·다운로드·시간표를 같은 시험으로 연결한다. */
  id: string;
  /** 시험 서버의 진행 상태. DRAFT=생성, ARMED=연결 준비, OBSERVING=관측, FINISHING=마무리, FINISHED=확정, ERROR=오류. 사용자 프로그램의 내부 상태는 아니다. */
  state: "DRAFT" | "ARMED" | "OBSERVING" | "FINISHING" | "FINISHED" | "ERROR";
  /** 서버가 Runtime을 생성한 시각. 첫 주문·첫 장애 시각과 구분한다. */
  created_at: string;
  /** 이 시험의 인증된 HTTP/WS 통신을 처음 관측한 시각. 아직 통신이 없으면 null이며 사용자 프로그램의 시작 시각을 뜻하지 않는다. */
  first_seen_at: string | null;
  /** 인증된 HTTP/WS 통신을 마지막으로 관측한 시각. 이 값만으로 사용자 프로그램이 계속 실행 중인지 단정할 수 없다. */
  last_seen_at: string | null;
  /** 장애 발동 정보. 사례를 선택했다는 사실과 실제 장애가 실행됐다는 사실을 구분해서 표시한다. */
  fault: {
    /** 선택된 장애가 실제 발동했는지 여부. false이면 장애를 겪었다고 판단하면 안 된다. */
    triggered: boolean;
    /** 최초 실제 장애 발동 시각(시간대가 포함된 ISO 문자열). 미발동이면 null이다. */
    at: string | null;
    /** 현재 백엔드는 선택한 case_id를 반환한다. 실제 발동 여부는 이 값이 아니라 triggered로 확인한다. */
    kind: string | null
  };
  /** 서버가 정규화해 보관한 적용 입력. 원본 UI 입력과 다르며, 서버 응답에는 사례 정의 스냅샷 등 추가 필드도 포함된다. */
  spec: RunInput;
  /** 적용 명세 JSON으로 계산한 SHA-256 값. 명세를 식별하며 Git 커밋 해시나 외부 자료의 진위 보증은 아니다. */
  resolved_hash?: string;
  /** 조회 시점의 시험 서버 모의 원장. 실제 NH 계좌 원장이 아니며 관찰 마감 당시 판정용 상태와 다를 수 있다. */
  ledger: {
    /** 현재 종목별 보유 수량(종목 코드 → 부호 있는 수량). 실제 NH 잔고나 사용자 프로그램의 내부 포지션이 아니다. */
    positions: unknown;
    /** 현재 모의 주문 원장 목록. 사용자가 선언한 intents와 다르며 체결·취소·잔량 등의 처리 상태를 담는다. */
    orders: unknown
  };
  /** 백엔드가 계산한 개별 검사 목록. 프론트엔드가 사용자 코드나 화면 표시만으로 다시 판정하는 것은 아니다. */
  checks: Check[];
  /** 선택한 사례와 관찰 범위에 대한 전체 판정. PASS가 실제 시장이나 모든 장애에서의 안전성을 보증하지는 않는다. */
  verdict: string;
  /** 활성화 전에는 발동 대기 제한까지, 이후에는 관찰 마감까지 남은 초. 0이어도 자동으로 PASS라는 뜻은 아니다. 없으면 null이다. */
  remaining_seconds: number | null;
  /** 서버가 기록한 전체 사건 수(seq 기준). 주문 수나 체결 수와 같지 않다. */
  events_count: number;
  /** 서버가 모은 안내·미지원·처리 오류 등 상세 목록. 단순 정보도 포함될 수 있으므로 배열이 비어 있지 않다고 모두 FAIL은 아니다. */
  issues: unknown[];
  /** 서버가 시험을 FINISHED 또는 ERROR 상태로 표시했는지 나타내는 값. 개별 보고서 파일이 모두 존재함을 별도로 검증한 값은 아니다. */
  report_ready: boolean;
}

// base가 비어 있으면 현재 화면과 같은 서버로 요청한다. 개발 서버의 /api 프록시 설정은
// frontend/vite.config.ts에 있다. 실제 NH 기본 주소로 자동 전환하는 코드는 없다.
const base = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");

// 서버의 구조화된 오류를 가능한 한 그대로 보여 주되, HTML 오류 응답을
// 사용자 메시지에 섞지 않습니다. 인증 설정 파일은 이 함수로 읽지 않습니다.
// 입력: /api 뒤에 붙일 path, HTTP method, 선택 JSON body. 출력: Promise<T>.
// await 시 서버 응답 JSON을 얻는다. T는 타입 설명일 뿐 JSON 내용을 런타임에 검증하지 않는다.
export async function request<T>(
  path: string,
  method = "GET",
  body?: unknown,
): Promise<T> {
  // 객체 body가 있으면 JSON 문자열로 전송한다. 백엔드는 이를 body: dict로 받는다.
  // 요청 전송 자체가 시험 생성인지는 path에 따라 다르다(preview와 /runs를 구별).
  const response = await fetch(`${base}/api${path}`, {
    method,
    headers:
      body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const contentType = response.headers.get("content-type") || "";
  const data = contentType.includes("json") ? await response.json() : null;
  if (!response.ok) {
    const detail = data?.detail ?? data?.message ?? data?.error;
    throw new Error(
      typeof detail === "string"
        ? detail
        : detail
          ? JSON.stringify(detail)
          : `서버가 요청을 처리하지 못했습니다. (HTTP ${response.status})`,
    );
  }
  return data as T;
}

// 설정 또는 보고서를 Blob으로 받아 임시 링크로 브라우저 다운로드를 시작한다.
// 서버 결과 디렉터리에 쓰는 함수가 아니다. 현재 저장 이름은 인자로 준 fallbackFilename을 쓴다.
export async function download(
  path: string,
  fallbackFilename: string,
): Promise<void> {
  const response = await fetch(`${base}/api${path}`);
  if (!response.ok)
    throw new Error(`파일을 받지 못했습니다. (HTTP ${response.status})`);
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = fallbackFilename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// 서버에 연결되기 전에도 보이는 기본 설명 목록이다. 실제 시험 허용 목록과 YAML 로드는
// 백엔드 case_catalog.py가 담당하므로 여기만 추가해도 새 장애가 구현되지는 않는다.
export const CASES: LabCase[] = [
  {
    id: "normal_round_trip",
    title: "정상 왕복",
    description:
      "장애 없이 주문과 상태 조회를 연결하고, 시작 포지션으로 돌아오는지 확인합니다.",
    min_intents: 1,
    max_intents: 16,
  },
  {
    id: "normal_hold",
    title: "정상 보유",
    description: "선언한 주문 결과와 최종 보유 상태가 일치하는지 확인합니다.",
    min_intents: 1,
    max_intents: 16,
  },
  {
    id: "accepted_response_lost",
    title: "접수 후 응답 유실",
    description:
      "주문은 접수되었지만 응답이 늦어지는 상황에서 재조회와 중복 방지를 관찰합니다.",
    min_intents: 1,
    max_intents: 16,
  },
  {
    id: "cancel_fill_race",
    title: "취소 · 체결 경합",
    description:
      "취소 요청과 체결이 겹치는 상황에서 최종 주문 상태와 포지션을 확인합니다.",
    min_intents: 1,
    max_intents: 16,
  },
  {
    id: "second_leg_rejected_restore",
    title: "선택 진입 거절",
    description:
      "선택한 진입이 거절된 뒤 앞서 생긴 포지션을 복구하는지 확인합니다.",
    min_intents: 2,
    max_intents: 16,
  },
  {
    id: "ambiguous_order_candidates", title: "후보 주문 여러 개",
    description: "응답 불명 주문과 비슷한 외부 주문을 주입해 잘못된 취소·과잉 주문을 확인합니다.",
    min_intents: 1, max_intents: 16,
  },
  {
    id: "history_visibility_delayed", title: "주문내역 표시 지연",
    description: "원장에 접수된 주문을 조회에 늦게 보여 주며 중복 제출과 노출을 확인합니다.",
    min_intents: 1, max_intents: 16,
  },
  {
    id: "acceptance_delayed", title: "실제 접수 지연",
    description: "접수 대기 중 취소 거절과 나중 체결이 생기는 상황을 확인합니다.",
    min_intents: 1, max_intents: 16,
  },
  {
    id: "request_lost_before_acceptance", title: "접수 전 요청 유실",
    description: "주문 원장에 반영되기 전 응답이 실패했을 때 후속 행동을 확인합니다.",
    min_intents: 1, max_intents: 16,
  },
  {
    id: "timestamp_boundary", title: "접수 시각 경계",
    description: "초 단위 잘림과 표시 시각 차이에서 주문 식별·후속 주문을 확인합니다.",
    min_intents: 1, max_intents: 16,
  },
];
