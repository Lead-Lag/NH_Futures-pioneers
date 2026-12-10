import type { Check, LabEvent, RunView } from "./api";
import { describePlanProgress, sideLabel } from "./planProgressData";

/** 원본 사건 JSON보다 먼저 '무엇이 충족되고 무엇이 빠졌는지' 읽게 한다. */
export function PlanProgress({ run, check, events }: { run: RunView; check: Check; events: LabEvent[] }) {
  const progress = describePlanProgress(run, check, events);
  const failure = check.verdict === "FAIL";
  return (
    <div className="plan-progress">
      <strong className="plan-progress-heading">선언 진입별 체결 확인</strong>
      <p className={`plan-progress-summary ${failure ? "is-failure" : "is-waiting"}`} role="status">{progress.summary}</p>
      <div className="plan-progress-table-wrap">
        <table className="plan-progress-table">
          <caption className="sr-only">서버 판정 근거에 포함된 종목별 필요 체결과 실제 체결</caption>
          <thead><tr><th scope="col">선언 진입</th><th scope="col">필요 체결</th><th scope="col">실제 체결</th><th scope="col">확인 결과</th></tr></thead>
          <tbody>{progress.rows.map(row => {
            const state = !progress.available ? "waiting" : row.required === null ? "not-required"
              : row.missing === 0 ? "complete" : failure ? "missing" : "waiting";
            const result = !progress.available ? "근거 확인 중"
              : row.role === "rejected" ? "거절 대상 · 체결 불필요"
              : row.role === "later" ? "전량 체결 요구 없음"
              : row.role === "request_loss" ? "전량 체결 요구 없음"
              : row.missing === 0 ? "수량 충족"
              : `${row.missing}계약 ${failure ? "부족" : "미확인"}`;
            return <tr key={`${row.account}:${row.symbol}:${row.side}:${row.index}`} data-state={state}>
              <th scope="row" className="plan-progress-instrument"><span>{row.name} · {sideLabel(row.side)} {row.declared}계약</span><small>{row.symbol} · 계좌 {row.account}</small></th>
              <td>{row.required === null ? "요구 없음" : `${row.required}계약`}</td>
              <td>{progress.available && row.filled !== null ? `${row.filled}계약` : "확인 중"}</td>
              <td className={state === "missing" ? "plan-progress-missing" : undefined}>{result}</td>
            </tr>;
          })}</tbody>
        </table>
      </div>
      <p className="plan-progress-note">서버가 이 검사에 연결한 근거 체결만 표시합니다. 현재 보유나 마감 뒤 체결·정리 주문으로 진입을 대신 계산하지 않습니다.</p>
      <p className="plan-progress-note">근거 사건에는 성공한 체결도 포함됩니다. 근거를 누르면 해당 원본 JSON을 확인할 수 있으며, 그 사건 자체가 오류라는 뜻은 아닙니다.</p>
    </div>
  );
}
