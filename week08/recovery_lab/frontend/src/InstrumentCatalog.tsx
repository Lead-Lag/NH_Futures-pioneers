// 조회는 Recovery Lab의 로컬 목록만 사용한다. 선택 전에는 시험 입력을 바꾸지 않는다.
import { useEffect, useState } from "react";
import { request } from "./api";
import type { MasterInstrument, MasterSearchResult } from "./api";
import { Icon } from "./components";

interface Props {
  /** 검색할 NH 요청 시장. 사용자가 종목 행에서 선택한 값을 사용한다. */
  market: "domestic" | "overseas";
  /** 여러 종목 행의 접근성 이름을 구분한다. */
  label: string;
  /** 사용자가 누른 종목만 현재 행에 적용한다. 주문·시험 생성 함수가 아니다. */
  onApply: (entry: MasterInstrument) => void;
}

export function InstrumentCatalog({ market, label, onApply }: Props) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [result, setResult] = useState<MasterSearchResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => { setOffset(0); setResult(null); }, [market]);
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setBusy(true);
    setError("");
    const timer = window.setTimeout(() => {
      const params = new URLSearchParams({ q: query, market, offset: String(offset), limit: "20" });
      void request<MasterSearchResult>(`/instruments?${params}`).then(data => {
        if (!cancelled) setResult(data);
      }).catch(cause => {
        if (!cancelled) { setResult(null); setError(cause instanceof Error ? cause.message : "목록을 읽지 못했습니다."); }
      }).finally(() => { if (!cancelled) setBusy(false); });
    }, 180);
    // 검색어나 시장을 바꾼 뒤 도착한 이전 응답을 현재 결과로 사용하지 않는다.
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [open, query, market, offset]);

  const entries = result?.items.filter(item => item.market === market) || [];
  return (
    <div className="instrument-catalog">
      <button className="text-button" type="button" onClick={() => setOpen(value => !value)} aria-expanded={open}>
        <Icon name="grid" size={15} /> 마스터에서 종목 찾기 {open ? "닫기" : "열기"}
      </button>
      {open && <div className="catalog-body">
        <p className="inline-help">
          {market === "domestic" ? "국내" : "해외"} 단일 선물의 보관 마스터입니다. 현재 거래 가능 여부·실시간 시세를 보증하지 않습니다.
          직접 입력도 계속 사용할 수 있습니다.
        </p>
        <label className="field"><span>{label} 마스터 검색</span>
          <input value={query} onChange={event => { setQuery(event.target.value); setOffset(0); }}
            placeholder="종목 코드·한글명·영문명·거래소" autoComplete="off" />
        </label>
        {busy && <p className="subtle" role="status">종목 목록을 읽고 있습니다.</p>}
        {error && <p className="form-error" role="alert">{error}</p>}
        {!busy && result && <p className="inline-help">
          보관 목록 {result.total.toLocaleString()}개 중 검색 {result.matched.toLocaleString()}개 · 자료 기준일 미확인
        </p>}
        {!busy && result && !entries.length && <p className="subtle">검색 결과가 없습니다. 코드와 시험 정보는 직접 입력할 수 있습니다.</p>}
        {!busy && entries.length > 0 && <ul className="catalog-results">
          {entries.map(entry => <li key={entry.id}>
            <div><strong>{entry.name}</strong><code>{entry.symbol}</code>
              <small>{entry.exchange || "국내"} · 만기 원본 {entry.expiry_raw || "없음"} · 틱 {entry.tick_size ?? "직접 입력"} · 승수 {entry.multiplier ?? "직접 입력"}</small>
              <small>{entry.expiry_information}</small>
              {entry.realtime_symbol !== entry.symbol && <small>실시간 코드: {entry.realtime_symbol} — 주문 코드와 다릅니다. 현재 가상 구독은 등록한 주문 코드 기준입니다.</small>}
            </div>
            <button className="text-button" type="button" onClick={() => { onApply(entry); setOpen(false); }}
              aria-label={`${entry.name} ${entry.symbol} 종목 정보 적용`}>선택·적용</button>
          </li>)}
        </ul>}
        {!busy && result && <div className="catalog-pagination">
          <button className="text-button" type="button" disabled={offset === 0} onClick={() => setOffset(value => Math.max(0, value - 20))}>이전</button>
          <span>{result.matched ? offset + 1 : 0}–{Math.min(offset + entries.length, result.matched)}</span>
          <button className="text-button" type="button" disabled={offset + 20 >= result.matched} onClick={() => setOffset(value => value + 20)}>다음</button>
        </div>}
        <p className="inline-help">
          이름·코드·시장·거래소와 확인된 틱·승수만 적용합니다. 국내 마스터에는 틱이 없고, 해외 승수는 추정하지 않습니다.
          만기 원본을 최종 거래일로 자동 대입하지 않습니다. 다른 종목으로 바꾸면 종목 행의 이전 가격·보유·만기·봉은 비웁니다. 예상 주문의 방향·수량도 검토해 주세요.
        </p>
      </div>}
    </div>
  );
}
