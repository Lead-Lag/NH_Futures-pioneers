import type { Bar } from "./api";

const columns = ["start", "open", "high", "low", "close", "volume"] as const;
const numeric = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;

// Date.parse는 2월 30일을 3월로 보정할 수 있으므로 달력 날짜도 별도로 확인한다.
export function isCalendarDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith("0000-")) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

function validStart(value: string): boolean {
  const match = /^(\d{4}-\d{2}-\d{2})T([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d)(?:\.\d+)?)?(Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)?$/.exec(value);
  return !!match && isCalendarDate(match[1]) && Number.isFinite(Date.parse(value));
}

// RFC 4180의 인용부호·이스케이프·CRLF를 처리한다. 외부 CSV 라이브러리나 서버 호출은 필요 없다.
function csvRows(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [], field = "", quoted = false, closed = false;
  const finishField = () => { row.push(field.trim()); field = ""; closed = false; };
  const finishRow = () => { finishField(); if (row.length !== 1 || row[0] !== "") rows.push(row); row = []; };
  for (let index = 0; index < text.length; index += 1) {
    const ch = text[index];
    if (quoted) {
      if (ch === '"' && text[index + 1] === '"') { field += '"'; index += 1; }
      else if (ch === '"') { quoted = false; closed = true; }
      else field += ch;
    } else if (ch === ",") finishField();
    else if (ch === "\r" || ch === "\n") {
      finishRow();
      if (ch === "\r" && text[index + 1] === "\n") index += 1;
    } else if (ch === '"') {
      if (closed || field.trim()) throw new Error("CSV 인용부호 위치가 잘못됐습니다.");
      field = ""; quoted = true;
    } else {
      if (closed && ch.trim()) throw new Error("CSV 인용부호 뒤에는 쉼표 또는 줄바꿈이 필요합니다.");
      if (!closed) field += ch;
    }
  }
  if (quoted) throw new Error("CSV 인용부호가 닫히지 않았습니다.");
  finishRow();
  return rows;
}

function normalizeBars(values: unknown[]): Bar[] {
  const seen = new Set<string>();
  return values.map((value, index) => {
    const label = `봉 ${index + 1}`;
    if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error(`${label}: 봉 자료는 객체여야 합니다.`);
    const row = value as Record<string, unknown>;
    const start = typeof row.start === "string" ? row.start.trim() : "";
    if (!validStart(start)) throw new Error(`${label}: start에는 실제 날짜의 ISO 시각을 입력하세요(예: 2026-12-10T09:00:00+09:00).`);
    // 시간대가 생략된 값은 백엔드와 똑같이 KST로 비교한다.
    const instant = String(Date.parse(/[Zz]|[+-]\d{2}:\d{2}$/.test(start) ? start : `${start}+09:00`));
    if (seen.has(instant)) throw new Error(`${label}: 같은 시작 시각의 봉이 중복되었습니다.`);
    seen.add(instant);
    const numbers: Record<string, number> = {};
    for (const key of ["open", "high", "low", "close", "volume"] as const) {
      if (typeof row[key] !== "number" || !Number.isFinite(row[key])) throw new Error(`${label}: ${key}에는 빈칸이 아닌 유한한 숫자가 필요합니다.`);
      numbers[key] = row[key];
    }
    if (["open", "high", "low", "close"].some(key => numbers[key] <= 0)) throw new Error(`${label}: 가격은 양수여야 합니다.`);
    if (!Number.isSafeInteger(numbers.volume) || numbers.volume < 0) throw new Error(`${label}: volume은 0 이상의 안전한 정수여야 합니다.`);
    if (numbers.low > Math.min(numbers.open, numbers.close) || numbers.high < Math.max(numbers.open, numbers.close) || numbers.low > numbers.high) throw new Error(`${label}: 고가·저가가 시가와 종가를 포함해야 합니다.`);
    // 원본의 추가 필드·객체 참조를 넘기지 않고 공통 자료형만 새로 만든다.
    return {start, open: numbers.open, high: numbers.high, low: numbers.low, close: numbers.close, volume: numbers.volume};
  });
}

/** JSON 배열 또는 헤더를 가진 UTF-8 CSV를 같은 봉 자료형으로 읽는다. 주문·재생은 수행하지 않는다. */
export function parseBarsText(text: string): Bar[] {
  const content = text.replace(/^\uFEFF/, "").trim();
  if (!content) return [];
  if (content.startsWith("[") || content.startsWith("{")) {
    let values: unknown;
    try { values = JSON.parse(content); } catch { throw new Error("봉 JSON의 문법을 확인해 주세요."); }
    if (!Array.isArray(values)) throw new Error("봉 JSON은 객체 하나가 아니라 배열이어야 합니다.");
    return normalizeBars(values);
  }
  const rows = csvRows(content);
  const header = rows.shift()?.map(value => value.toLowerCase()) || [];
  if (header.length !== columns.length || new Set(header).size !== header.length || columns.some(key => !header.includes(key))) {
    throw new Error("CSV 헤더는 start,open,high,low,close,volume 여섯 열이어야 합니다(순서는 바꿀 수 있습니다).");
  }
  return normalizeBars(rows.map((row, index) => {
    if (row.length !== header.length) throw new Error(`CSV ${index + 2}행: 열 수가 헤더와 다릅니다.`);
    return Object.fromEntries(header.map((key, col) => {
      const value = row[col];
      if (key === "start") return [key, value];
      if (!value || !numeric.test(value)) throw new Error(`CSV ${index + 2}행: ${key}에 유효한 숫자를 입력하세요.`);
      return [key, Number(value)];
    }));
  }));
}
