import type { Check, LabEvent, RunView } from "./api";

export interface PlanProgressRow {
  index: number;
  account: string;
  symbol: string;
  name: string;
  side: "BUY" | "SELL";
  declared: number;
  /** null은 이 사례에서 전량 진입 체결을 요구하지 않는 행이다. */
  required: number | null;
  /** 근거 사건이 덜 로드된 경우 0으로 추측하지 않고 null로 둔다. */
  filled: number | null;
  missing: number | null;
  role: "entry" | "rejected" | "later" | "request_loss";
}

export interface PlanProgress {
  available: boolean;
  missingEvidenceCount: number;
  rows: PlanProgressRow[];
  summary: string;
  mode: "entry" | "rejection" | "request_loss";
}

const record = (value: unknown): Record<string, unknown> | undefined =>
  value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : undefined;
export const sideLabel = (side: "BUY" | "SELL") => side === "BUY" ? "매수" : "매도";
const accountOf = (value: unknown) => typeof value === "string" && value ? value : "default";

/**
 * 서버의 판정을 다시 계산하지 않고 그 판정에 사용된 진입 체결을 설명한다.
 * 현재 원장이나 전체 시간표를 합산하면 마감 뒤 체결·복구가 이전 실패를
 * 지울 수 있다. 따라서 서버가 이 검사에 연결한 evidence_ids만 사용한다.
 * 이미 확정된 예전 실험에도 적용되며 저장된 판정은 변경하지 않는다.
 */
export function describePlanProgress(run: RunView, check: Check, events: LabEvent[]): PlanProgress {
  const spec = run.spec;
  const mode = spec.case_id === "request_lost_before_acceptance" ? "request_loss"
    : spec.case_id === "second_leg_rejected_restore" ? "rejection" : "entry";
  const rejectIndex = spec.reject_intent_index ?? 1;
  const rows: PlanProgressRow[] = spec.intents.map((intent, index) => {
    const account = accountOf(intent.account_id);
    const instrument = spec.instruments.find(item => item.symbol === intent.symbol && accountOf(item.account_id) === account);
    const role = mode === "request_loss" ? "request_loss"
      : mode === "rejection" && index === rejectIndex ? "rejected"
      : mode === "rejection" && index > rejectIndex ? "later" : "entry";
    return { index, account, symbol: intent.symbol, name: instrument?.name || intent.symbol,
      side: intent.side, declared: intent.quantity, required: role === "entry" ? intent.quantity : null,
      filled: null, missing: null, role };
  });
  // undefined는 구형/불완전 응답이다. 명시적인 [] (= 판정에 포함된 진입
  // 체결 근거 없음)와 구분해야 실제 0계약이라는 잘못된 설명을 피한다.
  if (!Array.isArray(check.evidence_ids)) {
    return { available: false, missingEvidenceCount: 0, rows, mode,
      summary: "이 기록에는 판정 근거 사건 목록이 없어 종목별 체결량을 확인할 수 없습니다." };
  }
  const byId = new Map<string, LabEvent>();
  for (const event of events) {
    if (event.run_id !== run.id) continue;
    byId.set(event.id, event);
    byId.set(String(event.seq), event); // 초기 보고서의 숫자 순번도 읽는다.
  }
  const ids = [...new Set(check.evidence_ids.map(String))];
  const missingEvidenceCount = ids.filter(id => !byId.has(id)).length;
  if (missingEvidenceCount) {
    return { available: false, missingEvidenceCount, rows, mode,
      summary: `판정 근거 사건 ${missingEvidenceCount}건을 아직 불러오지 못했습니다. 체결량을 0으로 표시하지 않습니다.` };
  }
  const referenced = ids.map(id => byId.get(id)!);
  const seenEvents = new Set<string>();
  const seenExecutions = new Set<string>();
  for (const row of rows) row.filled = 0;
  for (const event of referenced) {
    if (seenEvents.has(event.id)) continue;
    seenEvents.add(event.id);
    if (event.kind !== "order.filled") continue;
    const order = record(event.data.order);
    const execution = record(event.data.execution);
    if (!order || (order.owner !== undefined && order.owner !== "target")) continue;
    const account = accountOf(order.account_id);
    const matches = rows.filter(row => row.account === account && row.symbol === order.symbol && row.side === order.side);
    if (!matches.length) continue;
    const quantity = execution?.quantity;
    if (typeof quantity !== "number" || !Number.isSafeInteger(quantity) || quantity <= 0) {
      return { available: false, missingEvidenceCount: 0, rows: rows.map(row => ({ ...row, filled: null })), mode,
        summary: "판정 근거의 개별 체결 수량을 확인할 수 없습니다. 현재 원장으로 대신 계산하지 않습니다." };
    }
    // 부분체결의 증가분을 합산한다. order.filled 같은 누적 수량을 더하지 않는다.
    const executionKey = `${account}:${typeof execution?.id === "string" ? execution.id : event.id}`;
    if (seenExecutions.has(executionKey)) continue;
    seenExecutions.add(executionKey);
    for (const row of matches) row.filled = (row.filled ?? 0) + quantity;
  }
  for (const row of rows) row.missing = row.required === null ? null : Math.max(0, row.required - (row.filled ?? 0));
  let summary: string;
  if (check.verdict === "NOT_EXERCISED") {
    summary = "시작 제한 안에서 필수 시험 경로가 실행되지 않았습니다. 아래 수량은 판정 범위에 포함된 진입 체결만 나타냅니다.";
  } else if (mode === "request_loss") {
    summary = referenced.some(event => event.kind === "request.not_committed")
      ? "접수 전 요청 유실 경로를 관측했습니다. 이 사례는 선언 진입의 전량 체결을 요구하지 않습니다."
      : "접수 전 요청 유실 경로의 관측 여부를 확인합니다. 전량 진입 체결을 요구하는 사례가 아닙니다.";
  } else {
    const short = rows.filter(row => row.required !== null && (row.missing ?? 0) > 0);
    if (short.length) {
      summary = short.map(row => `${row.name} ${sideLabel(row.side)} ${row.filled}/${row.required} — ${row.name} 진입 ${check.verdict === "FAIL" ? "누락" : "체결 대기"}`).join(" · ");
    } else {
      summary = mode === "rejection"
        ? "거절 대상 이전 진입의 체결 수량을 확인했습니다. 지정 다리의 거절 여부는 서버 판정 설명과 함께 확인하세요."
        : "선언한 진입의 체결 수량을 확인했습니다. 순서 등 나머지 조건과 최종 판정은 서버 검사 결과를 따릅니다.";
    }
  }
  return { available: true, missingEvidenceCount: 0, rows, mode, summary };
}
