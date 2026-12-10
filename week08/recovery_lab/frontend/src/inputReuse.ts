import { initialForm, newInstrument, newIntent } from "./form";
import type { Form, InstrumentForm } from "./form";
import { parseBarsText } from "./barsInput";

type RecordValue = Record<string, unknown>;
const record = (value: unknown): value is RecordValue => !!value && typeof value === "object" && !Array.isArray(value);
const own = (value: RecordValue, key: string) => Object.prototype.hasOwnProperty.call(value, key);

function text(value: RecordValue, key: string, fallback = ""): string {
  if (!own(value, key) || value[key] === undefined || value[key] === null) return fallback;
  if (typeof value[key] !== "string") throw new Error(`${key}: 문자열이어야 합니다.`);
  return value[key];
}

function numericText(value: RecordValue, key: string, fallback = ""): string {
  if (!own(value, key) || value[key] === undefined || value[key] === null) return fallback;
  const raw = value[key];
  if (typeof raw === "number" && Number.isFinite(raw)) return String(raw);
  if (typeof raw === "string" && (!raw.trim() || /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(raw.trim())) && (!raw.trim() || Number.isFinite(Number(raw)))) return raw;
  throw new Error(`${key}: 유한한 숫자여야 합니다. true/false는 수량으로 읽지 않습니다.`);
}

/** 저장한 입력값만 새 편집 폼으로 옮긴다. 인증정보·실행 ID·판정·주문은 복사하지 않는다. */
export function formFromInput(value: unknown): Form {
  if (!record(value)) throw new Error("시험 입력 JSON 객체를 선택해 주세요.");
  // 지원하는 포장을 명시한다. 임의 객체 안을 재귀 검색해 비슷한 자료를 정답처럼 고르지 않는다.
  let source = value;
  if (record(value.run) && record(value.run.input)) source = value.run.input;
  else if (record(value.input)) source = value.input;
  else if (record(value.user_input)) source = value.user_input;
  if (typeof source.case_id !== "string" || !source.case_id.trim() || !Array.isArray(source.instruments) || !Array.isArray(source.intents)) {
    throw new Error("사례·종목·예상 진입을 가진 시험 입력이 필요합니다. test.config.json은 접속 인증용이며 불러올 시험 설정이 아닙니다.");
  }
  if (source.instruments.length < 1 || source.instruments.length > 16 || source.intents.length > 16) throw new Error("시험 설정은 종목 1~16개와 예상 진입 최대 16개를 지원합니다.");
  const form = initialForm();
  form.case_id = source.case_id;
  form.title = text(source, "title");
  if (own(source, "goal")) {
    if (source.goal !== "restore_initial" && source.goal !== "hold_declared") throw new Error("지원하지 않는 최종 상태 목표입니다.");
    form.goal = source.goal;
  }
  for (const key of ["observation_seconds", "activation_timeout_seconds", "client_timeout_seconds", "response_delay_seconds", "target_intent_index", "reject_intent_index"] as const) {
    form[key] = numericText(source, key, form[key]);
  }
  form.instruments = source.instruments.map((raw, index) => {
    if (!record(raw)) throw new Error(`종목 ${index + 1}: 객체여야 합니다.`);
    const item: InstrumentForm = newInstrument();
    // account_id 자체가 없던 옛 단일계좌 입력만 서버의 호환 식별자 default를 사용한다.
    item.account_id = own(raw, "account_id") ? text(raw, "account_id") : "default";
    const market = text(raw, "market", "domestic");
    if (market !== "domestic" && market !== "overseas") throw new Error(`종목 ${index + 1}: 요청 시장이 잘못됐습니다.`);
    item.market = market;
    for (const key of ["symbol", "name", "exchange", "last_trade_date"] as const) item[key] = text(raw, key);
    for (const key of ["tick_size", "multiplier", "last", "bid", "ask", "orderable_quantity", "initial_position"] as const) item[key] = numericText(raw, key);
    if (own(raw, "bars") && raw.bars !== undefined && raw.bars !== null) {
      if (!Array.isArray(raw.bars) && typeof raw.bars !== "string") throw new Error(`종목 ${index + 1}: 봉 자료는 배열 또는 JSON·CSV 문자열이어야 합니다.`);
      item.bars = JSON.stringify(parseBarsText(typeof raw.bars === "string" ? raw.bars : JSON.stringify(raw.bars)), null, 2);
    }
    return item;
  });
  const accounts = new Map<string, "domestic" | "overseas">();
  for (const item of form.instruments) {
    const account = item.account_id.trim();
    if (accounts.has(account) && accounts.get(account) !== item.market) throw new Error("같은 시험 계좌 이름에 국내·해외 시장이 섞인 설정입니다. 원본의 계좌 구분을 확인해 주세요.");
    accounts.set(account, item.market);
  }
  form.accounts = [...accounts].map(([account_id, market]) => ({account_id, market}));
  form.intents = source.intents.map((raw, index) => {
    if (!record(raw)) throw new Error(`예상 진입 ${index + 1}: 객체여야 합니다.`);
    const intent = newIntent();
    intent.symbol = text(raw, "symbol");
    intent.quantity = numericText(raw, "quantity");
    const side = text(raw, "side");
    if (side !== "" && side !== "BUY" && side !== "SELL") throw new Error(`예상 진입 ${index + 1}: BUY 또는 SELL 방향이어야 합니다.`);
    intent.side = side;
    if (own(raw, "account_id")) intent.account_id = text(raw, "account_id");
    else {
      const matches = form.instruments.filter(item => item.symbol === intent.symbol);
      // 종목만으로 계좌를 확정할 수 없으면 빈 선택으로 남겨 사용자가 고치게 한다.
      intent.account_id = matches.length === 1 ? matches[0].account_id : "";
    }
    return intent;
  });
  if (!form.intents.length) form.intents = [newIntent()];
  if (own(source, "fault_options") && !record(source.fault_options)) throw new Error("장애 상세 조건은 객체여야 합니다.");
  const options = record(source.fault_options) ? source.fault_options : {};
  for (const key of ["history_delay_seconds", "acceptance_delay_seconds", "candidate_count", "candidate_offset_seconds", "timestamp_offset_seconds"] as const) form[key] = numericText(options, key, form[key]);
  if (own(options, "timestamp_precision")) {
    if (options.timestamp_precision !== "seconds" && options.timestamp_precision !== "milliseconds") throw new Error("시각 정밀도는 seconds 또는 milliseconds여야 합니다.");
    form.timestamp_precision = options.timestamp_precision;
  }
  if (own(source, "fill_schedule")) {
    if (!Array.isArray(source.fill_schedule)) throw new Error("부분체결 일정은 배열이어야 합니다.");
    const steps = source.fill_schedule.map((raw, index) => {
      if (!record(raw) || typeof raw.after_seconds !== "number" || !Number.isFinite(raw.after_seconds) || raw.after_seconds < 0 || raw.after_seconds > 3600 || !Number.isSafeInteger(raw.quantity) || Number(raw.quantity) < 1) throw new Error(`부분체결 ${index + 1}: 지연과 양의 정수 수량을 확인해 주세요.`);
      return {after_seconds: raw.after_seconds, quantity: raw.quantity};
    });
    form.fill_schedule = steps.length ? JSON.stringify(steps, null, 2) : "";
  }
  return form;
}
