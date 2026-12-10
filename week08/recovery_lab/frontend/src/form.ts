// 화면 문자열 → 서버 실행 선언 변환 경계. 이 파일은 주문을 보내지 않는다.
import type { Bar, FieldError, FillStep, RunInput } from "./api";
import { isCalendarDate, parseBarsText } from "./barsInput";

/** 화면에서 한 번 등록한 시험 계좌. 실제 인증정보는 포함하지 않는다. */
export interface AccountForm {
  account_id: string;
  market: "domestic" | "overseas";
}

export interface InstrumentForm {
  /** 사용자가 붙인 시험 계좌 이름. 실제 계좌번호·인증정보가 아니다. */
  account_id: string;
  /** 종목에서 추론하지 않고 사용자가 선택하는 NH 요청 형식. */
  market: "domestic" | "overseas";
  /** 해외 거래소 조회용 코드. 국내에는 빈 문자열을 둔다. */
  exchange: string;
  symbol: string;
  name: string;
  tick_size: string;
  multiplier: string;
  last: string;
  bid: string;
  ask: string;
  orderable_quantity: string;
  last_trade_date: string;
  /** 기존 보유도 허용. 미보유 역시 사용자가 0을 명시한다. */
  initial_position: string;
  bars: string;
}
export interface IntentForm {
  /** 계좌와 종목을 함께 선택하며 동일 종목의 다른 계좌와 혼동하지 않는다. */
  account_id: string;
  symbol: string;
  side: "" | "BUY" | "SELL";
  quantity: string;
}
export interface Form {
  case_id: string;
  title: string;
  observation_seconds: string;
  activation_timeout_seconds: string;
  client_timeout_seconds: string;
  response_delay_seconds: string;
  target_intent_index: string;
  /** 거절할 다리의 0부터 시작하는 번호. */
  reject_intent_index: string;
  goal: "restore_initial" | "hold_declared";
  accounts: AccountForm[];
  instruments: InstrumentForm[];
  intents: IntentForm[];
  /** 실제 접수와 독립적인 주문내역 표시 지연. */
  history_delay_seconds: string;
  /** 요청 수신 후 접수 확정 지연. */
  acceptance_delay_seconds: string;
  /** 추가로 주입할 외부 후보 주문 수. */
  candidate_count: string;
  /** 외부 후보 주문의 표시 시각 차이. */
  candidate_offset_seconds: string;
  /** 응답 표시 접수 시각의 오프셋. */
  timestamp_offset_seconds: string;
  /** 응답 표시 시각 정밀도. */
  timestamp_precision: "seconds" | "milliseconds";
  /** 선택 주문의 부분체결 일정을 JSON 배열로 편집하는 선택 입력. */
  fill_schedule: string;
}

// 식별자는 사용자 입력만 조합한다. 실제 계좌나 종목을 자동 조회하지 않는다.
export const instrumentKey = (account: string | undefined, symbol: string): string =>
  account?.trim() && account.trim() !== "default"
    ? `${account.trim()}::${symbol.trim()}`
    : symbol.trim();
export const newInstrument = (): InstrumentForm => ({
  account_id: "", market: "domestic", exchange: "", symbol: "", name: "",
  tick_size: "", multiplier: "", last: "", bid: "", ask: "",
  orderable_quantity: "", last_trade_date: "", initial_position: "", bars: "",
});
export const newIntent = (): IntentForm => ({ account_id: "", symbol: "", side: "", quantity: "" });
export const initialForm = (): Form => ({
  case_id: "normal_round_trip", title: "", observation_seconds: "30",
  activation_timeout_seconds: "120", client_timeout_seconds: "1",
  response_delay_seconds: "5", target_intent_index: "0", reject_intent_index: "1",
  goal: "restore_initial", accounts: [{account_id: "", market: "domestic"}],
  instruments: [newInstrument()], intents: [newIntent()],
  history_delay_seconds: "5", acceptance_delay_seconds: "5", candidate_count: "1",
  candidate_offset_seconds: "1", timestamp_offset_seconds: "0.2",
  timestamp_precision: "seconds", fill_schedule: "",
});

export function parseForm(form: Form): { input?: RunInput; errors: FieldError[] } {
  const errors: FieldError[] = [];
  const error = (field: string, message: string) => errors.push({field, message});
  if (!form.title.trim()) error("title", "실험 이름을 직접 입력해 주세요.");
  const num = (value: string, field: string, label: string,
    options: { integer?: boolean; min?: number; max?: number; strictMin?: boolean } = {}) => {
    // Number('')는 0이므로 변환하기 전에 빈 입력을 별도로 검사한다.
    if (!value.trim()) { error(field, `${label}을(를) 직접 입력해 주세요.`); return 0; }
    const parsed = Number(value);
    if (!Number.isFinite(parsed) || (options.integer && !Number.isSafeInteger(parsed))) {
      error(field, `${label}: ${options.integer ? "안전한 정수" : "유효한 숫자"}가 필요합니다.`);
    } else if (options.min !== undefined && (options.strictMin ? parsed <= options.min : parsed < options.min)) {
      error(field, `${label}: ${options.min}${options.strictMin ? "보다 큰" : " 이상의"} 값을 입력해 주세요.`);
    } else if (options.max !== undefined && parsed > options.max) error(field, `${label}: 최대 ${options.max}입니다.`);
    return parsed;
  };
  const usesResponseDelay = ["accepted_response_lost", "ambiguous_order_candidates", "history_visibility_delayed", "request_lost_before_acceptance", "timestamp_boundary"].includes(form.case_id);
  // 선택 사례가 쓰지 않는 숨긴 시간 필드는 과거 입력의 빈값 때문에 편집을 막지 않는다.
  // 이 값은 거래 사실이 아니며, 백엔드의 공통 자료형을 위한 비활성 기본값이다.
  const unusedTime = (value: string, fallback: number, positive: boolean): number => {
    const parsed = Number(value);
    return value.trim() && Number.isFinite(parsed) && (positive ? parsed > 0 : parsed >= 0) ? parsed : fallback;
  };
  if (form.instruments.length < 1 || form.instruments.length > 16) error("instruments", "종목은 1~16개까지 입력하세요.");
  if (form.intents.length < 1 || form.intents.length > 16) error("intents", "예상 진입은 1~16개까지 입력하세요.");
  const registered = new Map<string, string>();
  if (!form.accounts.length || form.accounts.length > 16) error("accounts", "시험 계좌는 1~16개 등록하세요.");
  form.accounts.forEach((item, index) => {
    const account = item.account_id.trim(), prefix = `accounts.${index}`;
    if (!account || account.includes("::") || account.length > 80) error(`${prefix}.account_id`, "시험 계좌 이름은 비어 있지 않은 80자 이하 문자열이며 ::를 포함할 수 없습니다.");
    if (registered.has(account)) error(`${prefix}.account_id`, "시험 계좌 이름이 중복되었습니다.");
    if (item.market !== "domestic" && item.market !== "overseas") error(`${prefix}.market`, "시험 계좌의 요청 시장을 선택하세요.");
    registered.set(account, item.market);
  });
  const accountMarkets = new Map<string, string>();
  const instruments = form.instruments.map((item, index) => {
    const prefix = `instruments.${index}`, label = `종목 ${index + 1}`;
    const account = item.account_id.trim(), symbol = item.symbol.trim();
    if (!account) error(`${prefix}.account_id`, `${label}의 시험 계좌 이름을 직접 입력해 주세요.`);
    if (account.length > 80) error(`${prefix}.account_id`, "시험 계좌 이름은 80자 이하여야 합니다.");
    if (account.includes("::")) error(`${prefix}.account_id`, "시험 계좌 이름에 ::는 사용할 수 없습니다.");
    if (!registered.has(account)) error(`${prefix}.account_id`, `${label}에 등록한 시험 계좌를 선택해 주세요.`);
    else if (registered.get(account) !== item.market) error(`${prefix}.market`, `${label}의 시장이 선택한 시험 계좌와 다릅니다.`);
    if (accountMarkets.has(account) && accountMarkets.get(account) !== item.market) error(`${prefix}.market`, "같은 시험 계좌 이름은 국내·해외를 섞어 사용할 수 없습니다.");
    accountMarkets.set(account, item.market);
    if (!symbol) error(`${prefix}.symbol`, `${label}의 종목 코드를 입력해 주세요.`);
    if (!item.name.trim()) error(`${prefix}.name`, `${label}의 종목명을 입력해 주세요.`);
    if (item.market === "overseas" && !item.exchange.trim()) error(`${prefix}.exchange`, `${label}의 해외 거래소 코드를 직접 입력해 주세요.`);
    const expiry = item.last_trade_date.trim();
    if (expiry && !isCalendarDate(expiry)) error(`${prefix}.last_trade_date`, `${label}의 최종 거래일은 YYYY-MM-DD 형식의 실제 날짜여야 합니다.`);
    let bars: Bar[] | undefined;
    if (item.bars.trim()) {
      try {
        bars = parseBarsText(item.bars);
      } catch (cause) { error(`${prefix}.bars`, `${label}: ${cause instanceof Error ? cause.message : "봉 자료를 읽지 못했습니다."}`); }
    }
    return {
      account_id: account, market: item.market, exchange: item.exchange.trim(), symbol, name: item.name.trim(),
      tick_size: num(item.tick_size, `${prefix}.tick_size`, `${label} 호가 단위`, {min: 0, strictMin: true}),
      multiplier: num(item.multiplier, `${prefix}.multiplier`, `${label} 승수`, {min: 0, strictMin: true}),
      last: num(item.last, `${prefix}.last`, `${label} 현재가`, {min: 0, strictMin: true}),
      bid: num(item.bid, `${prefix}.bid`, `${label} 매수 호가`, {min: 0, strictMin: true}),
      ask: num(item.ask, `${prefix}.ask`, `${label} 매도 호가`, {min: 0, strictMin: true}),
      orderable_quantity: num(item.orderable_quantity, `${prefix}.orderable_quantity`, `${label} 주문 가능 수량`, {integer: true, min: 0}),
      initial_position: num(item.initial_position, `${prefix}.initial_position`, `${label} 초기 포지션`, {integer: true}),
      ...(expiry ? {last_trade_date: expiry} : {}), ...(bars ? {bars} : {}),
    };
  });
  const keys = instruments.map(item => instrumentKey(item.account_id, item.symbol));
  if (new Set(keys).size !== keys.length) error("instruments", "같은 시험 계좌의 종목 코드가 중복됩니다.");
  const intents: RunInput["intents"] = form.intents.flatMap((item, index) => {
    if (!instruments.some(instrument => instrument.account_id === item.account_id && instrument.symbol === item.symbol)) error(`intents.${index}.symbol`, `예상 주문 ${index + 1}의 계좌·종목을 선택해 주세요.`);
    const quantity = num(item.quantity, `intents.${index}.quantity`, `예상 주문 ${index + 1} 수량`, {integer: true, min: 1});
    if (item.side !== "BUY" && item.side !== "SELL") { error(`intents.${index}.side`, `예상 주문 ${index + 1}의 방향을 선택해 주세요.`); return []; }
    return [{account_id: item.account_id, symbol: item.symbol, side: item.side, quantity}];
  });
  const intentKeys = intents.map(item => instrumentKey(item.account_id, item.symbol));
  if (new Set(intentKeys).size !== intentKeys.length) error("intents", "이번 시험은 같은 계좌·종목에 진입 선언 하나만 허용합니다.");
  if (keys.some(key => !intentKeys.includes(key))) error("intents", "등록한 각 계좌·종목에 예상 진입을 하나씩 선언해 주세요.");
  const rejectedCase = form.case_id === "second_leg_rejected_restore";
  if (rejectedCase && intents.length < 2) error("intents", "선택 진입 거절 시험에는 예상 주문이 최소 2건 필요합니다.");
  const target = num(rejectedCase ? form.reject_intent_index : form.target_intent_index, rejectedCase ? "reject_intent_index" : "target_intent_index", "장애 대상 진입", {integer: true, min: rejectedCase ? 1 : 0, max: Math.max(0, intents.length - 1)});
  let fillSchedule: FillStep[] | undefined;
  if (form.fill_schedule.trim()) {
    try {
      const parsed: unknown = JSON.parse(form.fill_schedule);
      if (!Array.isArray(parsed) || !parsed.length || parsed.length > 100 || parsed.some((step) => !step || typeof step !== "object" || typeof step.after_seconds !== "number" || !Number.isFinite(step.after_seconds) || step.after_seconds < 0 || step.after_seconds > 3600 || !Number.isSafeInteger(step.quantity) || step.quantity < 1)) throw new Error();
      fillSchedule = parsed as FillStep[];
    } catch { error("fill_schedule", "부분체결 일정은 after_seconds(0 이상 초), quantity(양의 정수)를 가진 JSON 배열이어야 합니다."); }
  }
  if (fillSchedule && fillSchedule.reduce((sum, step) => sum + step.quantity, 0) > (intents[rejectedCase ? 0 : target]?.quantity ?? 0)) {
    error("fill_schedule", "부분체결 일정의 수량 합계는 선택한 진입 수량을 초과할 수 없습니다.");
  }
  const faultOptions: NonNullable<RunInput["fault_options"]> = {};
  if (form.case_id === "ambiguous_order_candidates") {
    faultOptions.candidate_count = num(form.candidate_count, "fault_options.candidate_count", "외부 후보 주문 수", {integer: true, min: 1, max: 20});
    faultOptions.candidate_offset_seconds = num(form.candidate_offset_seconds, "fault_options.candidate_offset_seconds", "후보 표시 시각 차이", {min: 0, max: 3600});
  }
  if (form.case_id === "history_visibility_delayed") faultOptions.history_delay_seconds = num(form.history_delay_seconds, "fault_options.history_delay_seconds", "주문내역 표시 지연", {min: 0, strictMin: true});
  if (form.case_id === "acceptance_delayed") faultOptions.acceptance_delay_seconds = num(form.acceptance_delay_seconds, "fault_options.acceptance_delay_seconds", "실제 접수 지연", {min: 0, strictMin: true});
  if (form.case_id === "timestamp_boundary") {
    faultOptions.timestamp_offset_seconds = num(form.timestamp_offset_seconds, "fault_options.timestamp_offset_seconds", "표시 접수 시각 오프셋", {min: -3600, max: 3600});
    faultOptions.timestamp_precision = form.timestamp_precision;
  }
  const input: RunInput = {
    case_id: form.case_id, title: form.title.trim(), instruments, intents,
    observation_seconds: num(form.observation_seconds, "observation_seconds", "관찰 시간", {min: 1, max: 300}),
    activation_timeout_seconds: num(form.activation_timeout_seconds, "activation_timeout_seconds", "시험 발동 대기", {min: 0, strictMin: true}),
    client_timeout_seconds: usesResponseDelay ? num(form.client_timeout_seconds, "client_timeout_seconds", "클라이언트 타임아웃", {min: 0, strictMin: true}) : unusedTime(form.client_timeout_seconds, 1, true),
    response_delay_seconds: usesResponseDelay ? num(form.response_delay_seconds, "response_delay_seconds", "응답 지연", {min: 0}) : unusedTime(form.response_delay_seconds, 0, false),
    target_intent_index: rejectedCase ? 0 : target, reject_intent_index: rejectedCase ? target : undefined,
    goal: form.goal, fault_options: faultOptions, ...(fillSchedule ? {fill_schedule: fillSchedule} : {}),
  };
  if (usesResponseDelay && input.response_delay_seconds <= input.client_timeout_seconds) {
    error("response_delay_seconds", "이 사례의 응답 지연은 대상 프로그램의 타임아웃보다 길어야 합니다.");
  }
  return errors.length ? {errors} : {input, errors};
}
