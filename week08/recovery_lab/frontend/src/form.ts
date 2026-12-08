import type { Bar, FieldError, RunInput } from "./api";

export interface InstrumentForm {
  symbol: string;
  name: string;
  tick_size: string;
  multiplier: string;
  last: string;
  bid: string;
  ask: string;
  orderable_quantity: string;
  last_trade_date: string;
  initial_position: string;
  bars: string;
}
export interface IntentForm {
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
  goal: "restore_initial" | "hold_declared";
  instruments: InstrumentForm[];
  intents: IntentForm[];
}
export const newInstrument = (): InstrumentForm => ({
  symbol: "",
  name: "",
  tick_size: "",
  multiplier: "",
  last: "",
  bid: "",
  ask: "",
  orderable_quantity: "",
  last_trade_date: "",
  initial_position: "",
  bars: "",
});
export const newIntent = (): IntentForm => ({
  symbol: "",
  side: "",
  quantity: "",
});
export const initialForm = (): Form => ({
  case_id: "normal_round_trip",
  title: "",
  observation_seconds: "30",
  activation_timeout_seconds: "120",
  client_timeout_seconds: "",
  response_delay_seconds: "5",
  target_intent_index: "0",
  goal: "restore_initial",
  instruments: [newInstrument()],
  intents: [newIntent()],
});

// 화면의 빈 문자열을 Number('')로 변환하면 사용자가 입력하지 않은 값을 0으로
// 오인합니다. 모든 숫자는 먼저 명시 입력 여부를 검사한 뒤 전송합니다.
export function parseForm(form: Form): {
  input?: RunInput;
  errors: FieldError[];
} {
  const errors: FieldError[] = [];
  if (!form.title.trim())
    errors.push({ field: "title", message: "실험 이름을 직접 입력해 주세요." });
  const num = (
    value: string,
    field: string,
    label: string,
    options: { integer?: boolean; min?: number; strictMin?: boolean } = {},
  ) => {
    if (!value.trim()) {
      errors.push({ field, message: `${label}을(를) 직접 입력해 주세요.` });
      return 0;
    }
    const parsed = Number(value);
    if (
      !Number.isFinite(parsed) ||
      (options.integer && !Number.isInteger(parsed))
    )
      errors.push({
        field,
        message: `${label}: ${options.integer ? "정수" : "유효한 숫자"}가 필요합니다.`,
      });
    else if (
      options.min !== undefined &&
      (options.strictMin ? parsed <= options.min : parsed < options.min)
    )
      errors.push({
        field,
        message: `${label}: ${options.min}${options.strictMin ? "보다 큰" : " 이상의"} 값을 입력해 주세요.`,
      });
    return parsed;
  };
  const instruments = form.instruments.map((item, index) => {
    const prefix = `instruments.${index}`;
    const label = `종목 ${index + 1}`;
    if (!item.symbol.trim())
      errors.push({
        field: `${prefix}.symbol`,
        message: `${label}의 종목 코드를 입력해 주세요.`,
      });
    if (!item.name.trim())
      errors.push({
        field: `${prefix}.name`,
        message: `${label}의 종목명을 입력해 주세요.`,
      });
    if (!/^\d{4}-\d{2}-\d{2}$/.test(item.last_trade_date))
      errors.push({
        field: `${prefix}.last_trade_date`,
        message: `${label}의 최종 거래일을 입력해 주세요.`,
      });
    let bars: Bar[] | undefined;
    if (item.bars.trim()) {
      try {
        const parsed: unknown = JSON.parse(item.bars);
        if (
          !Array.isArray(parsed) ||
          parsed.some(
            (bar) =>
              !bar ||
              typeof bar !== "object" ||
              typeof bar.start !== "string" ||
              Number.isNaN(Date.parse(bar.start)) ||
              ["open", "high", "low", "close", "volume"].some(
                (key) =>
                  typeof bar[key] !== "number" || !Number.isFinite(bar[key]),
              ),
          )
        )
          throw new Error();
        bars = parsed as Bar[];
      } catch {
        errors.push({
          field: `${prefix}.bars`,
          message: `${label}의 봉 데이터는 start(ISO 시각), open, high, low, close, volume을 가진 JSON 배열이어야 합니다.`,
        });
      }
    }
    return {
      symbol: item.symbol.trim(),
      name: item.name.trim(),
      tick_size: num(
        item.tick_size,
        `${prefix}.tick_size`,
        `${label} 호가 단위`,
        { min: 0, strictMin: true },
      ),
      multiplier: num(
        item.multiplier,
        `${prefix}.multiplier`,
        `${label} 승수`,
        { min: 0, strictMin: true },
      ),
      last: num(item.last, `${prefix}.last`, `${label} 현재가`, {
        min: 0,
        strictMin: true,
      }),
      bid: num(item.bid, `${prefix}.bid`, `${label} 매수 호가`, {
        min: 0,
        strictMin: true,
      }),
      ask: num(item.ask, `${prefix}.ask`, `${label} 매도 호가`, {
        min: 0,
        strictMin: true,
      }),
      orderable_quantity: num(
        item.orderable_quantity,
        `${prefix}.orderable_quantity`,
        `${label} 주문 가능 수량`,
        { integer: true, min: 0 },
      ),
      initial_position: num(
        item.initial_position,
        `${prefix}.initial_position`,
        `${label} 초기 포지션`,
        { integer: true },
      ),
      last_trade_date: item.last_trade_date,
      ...(bars ? { bars } : {}),
    };
  });
  if (
    new Set(instruments.map((item) => item.symbol)).size !== instruments.length
  )
    errors.push({
      field: "instruments",
      message: "종목 코드는 서로 달라야 합니다.",
    });
  const intents: RunInput["intents"] = form.intents.flatMap((item, index) => {
    if (
      !item.symbol ||
      !instruments.some((instrument) => instrument.symbol === item.symbol)
    )
      errors.push({
        field: `intents.${index}.symbol`,
        message: `예상 주문 ${index + 1}의 종목을 선택해 주세요.`,
      });
    const quantity = num(
      item.quantity,
      `intents.${index}.quantity`,
      `예상 주문 ${index + 1} 수량`,
      { integer: true, min: 1 },
    );
    // 매수·매도는 사용자가 선택해야 하는 거래 사실입니다. 빈 선택을 기본
    // 방향으로 치환하지 않고, 유효한 방향을 선택한 주문만 정규화합니다.
    if (item.side !== "BUY" && item.side !== "SELL") {
      errors.push({
        field: `intents.${index}.side`,
        message: `예상 주문 ${index + 1}의 방향을 선택해 주세요.`,
      });
      return [];
    }
    return [{ symbol: item.symbol, side: item.side, quantity }];
  });
  if (
    form.case_id === "second_leg_rejected_restore" &&
    form.intents.length !== 2
  )
    errors.push({
      field: "intents",
      message: "두 번째 주문 거절 실험은 예상 주문 2건이 필요합니다.",
    });
  const input: RunInput = {
    case_id: form.case_id,
    title: form.title.trim(),
    instruments,
    intents,
    observation_seconds: num(
      form.observation_seconds,
      "observation_seconds",
      "관찰 시간",
      { integer: true, min: 1 },
    ),
    activation_timeout_seconds: num(
      form.activation_timeout_seconds,
      "activation_timeout_seconds",
      "시험 발동 대기 시간",
      { integer: true, min: 1 },
    ),
    client_timeout_seconds: num(
      form.client_timeout_seconds,
      "client_timeout_seconds",
      "클라이언트 타임아웃",
      { min: 0, strictMin: true },
    ),
    response_delay_seconds: num(
      form.response_delay_seconds,
      "response_delay_seconds",
      "응답 지연 시간",
      { min: 0, strictMin: true },
    ),
    target_intent_index:
      form.case_id === "second_leg_rejected_restore"
        ? 1
        : Number(form.target_intent_index),
    goal: form.goal,
  };
  return errors.length ? { errors } : { input, errors };
}
