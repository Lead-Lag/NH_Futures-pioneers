// 마스터 응답이 늦게 와도 최신 편집 상태에서 선택을 반영하는 순수 함수다.
import type { MasterInstrument } from "./api";
import type { Form, InstrumentForm } from "./form";
import { applyMasterInstrument } from "./catalogForm";

const identityFields = ["symbol", "name", "account_id", "market", "exchange"] as const;

/**
 * expected는 사용자가 검색·선택을 시작했을 때의 종목 식별값이다.
 * 시세·수량 등은 검색이 진행되는 동안 고칠 수 있으므로 과거 값을 복사하지 않고
 * 항상 previous의 최신 종목·예상 주문 배열에서 새 배열을 만든다.
 */
export function applyInstrumentSelection(
  previous: Form,
  index: number,
  entry: MasterInstrument,
  expected: InstrumentForm,
): Partial<Form> {
  const current = previous.instruments[index];
  if (!current || identityFields.some(key => current[key] !== expected[key])
    || entry.market !== current.market) return {};

  const selected = applyMasterInstrument(current, entry);
  const symbol = current.symbol.trim(), account = current.account_id.trim();
  return {
    instruments: previous.instruments.map((item, i) => i === index ? selected : item),
    // 원래 선택된 진입만 갱신한다. 아직 비어 있는 진입을 임의로 연결하지 않는다.
    intents: symbol ? previous.intents.map(intent =>
      intent.symbol === symbol && intent.account_id === account
        ? { ...intent, symbol: selected.symbol, account_id: selected.account_id.trim() }
        : intent) : previous.intents,
  };
}
