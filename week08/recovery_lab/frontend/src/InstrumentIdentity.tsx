// 코드·이름으로 사용자가 선택한 종목을 보관 마스터에서만 조회한다. NH 접속은 없다.
import { useEffect, useRef, useState } from "react";
import type { InstrumentForm } from "./form";
import type { MasterInstrument, MasterSearchResult } from "./api";
import { request } from "./api";
import { Field } from "./components";

interface Props {
  item: InstrumentForm;
  label: string;
  onChange: (key: "symbol" | "name", value: string) => void;
  onApply: (entry: MasterInstrument) => void;
}

export function InstrumentIdentity({ item, label, onChange, onApply }: Props) {
  const latest = useRef(item);
  latest.current = item;
  const generation = useRef(0);
  // 불러온 설정·수동 수정값은 코드 칸을 잠깐 방문했다는 이유로 다시 채우지 않는다.
  const codeEdited = useRef(false);
  const [mode, setMode] = useState<"" | "name">("");
  const [candidates, setCandidates] = useState<MasterInstrument[]>([]);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  // 계좌/시장/종목/이름이 바뀌면 도착이 늦은 응답은 현재 입력을 덮어쓰지 못한다.
  useEffect(() => { generation.current += 1; setBusy(false); },
    [item.account_id, item.market, item.symbol, item.name]);
  useEffect(() => () => { generation.current += 1; }, []);

  async function completeCode() {
    const selected = latest.current;
    const code = selected.symbol.trim();
    if (!code) return;
    const ticket = ++generation.current;
    setBusy(true); setMessage(""); setCandidates([]); setMode("");
    try {
      const query = new URLSearchParams({ q: code, market: selected.market, limit: "100" });
      const result = await request<MasterSearchResult>(`/instruments?${query}`);
      const current = latest.current;
      if (ticket !== generation.current || current.symbol.trim() !== code || current.market !== selected.market
        || current.account_id !== selected.account_id || current.name !== selected.name) return;
      const exact = result.items.filter(entry => entry.market === selected.market && entry.symbol.toUpperCase() === code.toUpperCase()
        && (!selected.exchange || entry.exchange === selected.exchange));
      if (exact.length === 1) {
        onApply(exact[0]);
        setMessage("보관 마스터의 이름과 확인된 규격을 채웠습니다. 모든 값은 수정할 수 있습니다.");
      } else {
        setMessage(exact.length > 1 ? "코드 후보가 여러 개입니다. 마스터 검색에서 거래소와 월물을 선택해 주세요."
          : "일치하는 보관 코드가 없습니다. 종목명과 규격을 직접 입력할 수 있습니다.");
      }
    } catch {
      if (ticket === generation.current) setMessage("보관 목록을 읽지 못했습니다. 직접 입력은 계속할 수 있습니다.");
    } finally { if (ticket === generation.current) setBusy(false); }
  }

  // 이름은 여러 월물과 일치할 수 있으므로 후보만 제시하고 사용자가 선택한다.
  useEffect(() => {
    if (mode !== "name" || !item.name.trim()) { setCandidates([]); return; }
    let cancelled = false;
    const selected = item;
    setBusy(true); setMessage("");
    const timer = window.setTimeout(() => {
      const query = new URLSearchParams({ q: selected.name.trim(), market: selected.market, limit: "8" });
      void request<MasterSearchResult>(`/instruments?${query}`).then(result => {
        const current = latest.current;
        if (cancelled || current.name !== selected.name || current.market !== selected.market
          || current.account_id !== selected.account_id || current.symbol !== selected.symbol) return;
        const matching = result.items.filter(entry => entry.market === selected.market);
        setCandidates(matching);
        setMessage(matching.length ? "월물·코드를 확인하고 선택하세요. 이름만으로 종목을 확정하지 않습니다."
          : "일치하는 보관 종목이 없습니다. 직접 입력할 수 있습니다.");
      }).catch(() => {
        if (!cancelled) { setCandidates([]); setMessage("보관 목록을 읽지 못했습니다. 직접 입력은 계속할 수 있습니다."); }
      }).finally(() => { if (!cancelled) setBusy(false); });
    }, 180);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [mode, item.name, item.symbol, item.market, item.account_id]);

  return <div className="instrument-identity">
    <div className="field-grid two">
      <Field label="종목 코드" required hint="입력 후 칸을 벗어나면 보관 목록의 정확한 코드를 조회합니다.">
        <input value={item.symbol} onChange={event => { codeEdited.current = true; generation.current += 1; setMessage(""); setCandidates([]); onChange("symbol", event.target.value); }}
          onBlur={() => { if (codeEdited.current) { codeEdited.current = false; void completeCode(); } }} placeholder="코드 직접 입력" autoComplete="off" />
      </Field>
      <Field label="종목명" required hint="이름으로 검색하고 월물 후보를 선택하거나 직접 수정하세요.">
        <input value={item.name} onChange={event => { generation.current += 1; setMode("name"); setCandidates([]); onChange("name", event.target.value); }}
          onFocus={() => { if (item.name.trim()) setMode("name"); }} placeholder="이름 직접 입력 또는 검색" autoComplete="off"
          aria-label={`${label} 종목명`} aria-expanded={candidates.length > 0} />
      </Field>
    </div>
    {busy && <p className="inline-help" role="status">보관 마스터를 확인하고 있습니다.</p>}
    {message && <p className="inline-help" role="status">{message}</p>}
    {!busy && candidates.length > 0 && <ul className="catalog-results identity-candidates" aria-label={`${label} 종목명 검색 후보`}>
      {candidates.map(entry => <li key={entry.id}><div><strong>{entry.name}</strong><code>{entry.symbol}</code>
        <small>{entry.exchange || "국내"} · 만기 원본 {entry.expiry_raw || "미확인"}</small></div>
        <button type="button" className="text-button" onClick={() => {
          generation.current += 1; setMode(""); setCandidates([]); setMessage("선택한 종목의 보관 정보를 채웠습니다. 수정할 수 있습니다."); onApply(entry);
        }}>선택·적용</button></li>)}
    </ul>}
  </div>;
}
