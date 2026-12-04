// 이 화면은 실험실 API만 호출합니다. 대상 프로그램이 사용하는 주문 API와
// 분리하여 화면 버튼이 실제 주문을 보내는 동작으로 오해되지 않게 합니다.
export interface LabCase {
  id: string;
  title: string;
  description: string;
  required_intents?: unknown;
  min_intents?: number;
  max_intents?: number;
  allowed_goals?: ("restore_initial" | "hold_declared")[];
  fault?: unknown;
  checks?: unknown;
  notes?: unknown;
}

export interface Instrument {
  symbol: string;
  name: string;
  tick_size: number;
  multiplier: number;
  last: number;
  bid: number;
  ask: number;
  orderable_quantity: number;
  last_trade_date: string;
  initial_position: number;
  bars?: Bar[];
}

export interface Bar {
  start: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}
export interface Intent {
  symbol: string;
  side: "BUY" | "SELL";
  quantity: number;
}
export interface RunInput {
  case_id: string;
  title: string;
  observation_seconds: number;
  activation_timeout_seconds: number;
  client_timeout_seconds: number;
  response_delay_seconds: number;
  target_intent_index: number;
  goal: "restore_initial" | "hold_declared";
  instruments: Instrument[];
  intents: Intent[];
}

export interface FieldError {
  field: string;
  message: string;
}
export interface Preview {
  valid: boolean;
  errors: FieldError[];
  resolved?: unknown;
  summary?: unknown;
}
export interface Check {
  id: string;
  title: string;
  verdict: string;
  message: string;
  evidence_ids?: string[];
}
export interface LabEvent {
  id: string;
  run_id: string;
  seq: number;
  at: string;
  elapsed_ms: number;
  kind: string;
  origin: string;
  data: Record<string, unknown>;
}
export interface RunView {
  id: string;
  state: "DRAFT" | "ARMED" | "OBSERVING" | "FINISHING" | "FINISHED" | "ERROR";
  created_at: string;
  first_seen_at: string | null;
  last_seen_at: string | null;
  fault: { triggered: boolean; at: string | null; kind: string | null };
  spec: RunInput;
  resolved_hash?: string;
  ledger: { positions: unknown; orders: unknown };
  checks: Check[];
  verdict: string;
  remaining_seconds: number | null;
  events_count: number;
  issues: unknown[];
  report_ready: boolean;
}

const base = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");

// 서버의 구조화된 오류를 가능한 한 그대로 보여 주되, HTML 오류 응답을
// 사용자 메시지에 섞지 않습니다. 인증 설정 파일은 이 함수로 읽지 않습니다.
export async function request<T>(
  path: string,
  method = "GET",
  body?: unknown,
): Promise<T> {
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

// 이 목록은 API 연결 전에도 읽을 수 있는 실험 규칙 설명입니다.
// 종목, 시세, 수량 등 실행 입력은 한 건도 포함하지 않습니다.
export const CASES: LabCase[] = [
  {
    id: "normal_round_trip",
    title: "정상 왕복",
    description:
      "장애 없이 주문과 상태 조회를 연결하고, 시작 포지션으로 돌아오는지 확인합니다.",
    min_intents: 1,
    max_intents: 2,
  },
  {
    id: "normal_hold",
    title: "정상 보유",
    description: "선언한 주문 결과와 최종 보유 상태가 일치하는지 확인합니다.",
    min_intents: 1,
    max_intents: 2,
  },
  {
    id: "accepted_response_lost",
    title: "접수 후 응답 유실",
    description:
      "주문은 접수되었지만 응답이 늦어지는 상황에서 재조회와 중복 방지를 관찰합니다.",
    min_intents: 1,
    max_intents: 2,
  },
  {
    id: "cancel_fill_race",
    title: "취소 · 체결 경합",
    description:
      "취소 요청과 체결이 겹치는 상황에서 최종 주문 상태와 포지션을 확인합니다.",
    min_intents: 1,
    max_intents: 2,
  },
  {
    id: "second_leg_rejected_restore",
    title: "두 번째 주문 거절",
    description:
      "두 번째 주문이 거절된 뒤 첫 번째 주문으로 생긴 포지션을 복구하는지 확인합니다.",
    min_intents: 2,
    max_intents: 2,
  },
];
