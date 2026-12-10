/** 마스터 선택은 사용자 동작이다. 계좌·시세·보유·최종 거래일을 추측하지 않는다. */
import type { InstrumentForm } from "./form";
import { newInstrument } from "./form";
import type { MasterInstrument } from "./api";

export function applyMasterInstrument(current: InstrumentForm, entry: MasterInstrument): InstrumentForm {
  // 이미 다른 종목을 입력했다면 종전 가격·봉·보유를 새 종목의 사실로 옮기지 않는다.
  // 계좌 별칭만 유지하고, 마스터에 없는 필드는 빈칸으로 다시 확인하게 한다.
  const changed = !!current.symbol.trim() &&
    (current.symbol.trim() !== entry.symbol || current.market !== entry.market || current.exchange.trim() !== entry.exchange);
  const base = changed ? newInstrument() : current;
  return {
    ...base,
    account_id: current.account_id,
    market: entry.market,
    exchange: entry.exchange,
    symbol: entry.symbol,
    name: entry.name,
    tick_size: entry.tick_size ?? (changed ? "" : current.tick_size),
    multiplier: entry.multiplier ?? (changed ? "" : current.multiplier),
  };
}
