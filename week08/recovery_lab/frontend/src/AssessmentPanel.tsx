// 이 화면은 서버가 계산한 결과를 설명한다. 요청이 조용하다는 이유로 사용자
// 프로그램의 내부 차단·종료·수신 성공을 추론하거나 별도 PASS를 만들지 않는다.
import type { RunView } from "./api";
import { Badge, Icon, Ledger, Notice } from "./components";

const outcomeLabels: Record<string, string> = {
  restored_initial: "초기 포지션 복원",
  initial_unchanged: "초기 포지션 유지(복구 아님)",
  holding_declared: "선언 포지션 보유",
  no_order_committed: "주문 접수 없음",
  unresolved_exposure: "미해결 노출",
  pending: "판정 진행 중",
  not_applicable: "정상 사례 · 해당 없음",
  fault_not_triggered: "장애 미발동 · 대기",
  settled: "대상 미체결 없음",
  open_orders: "미체결 남음",
  pending_acceptance: "접수 대기 주문 남음",
  no_additional_orders_observed: "장애 후 추가 접수 미관측",
  additional_orders_observed: "장애 후 추가 접수 관측",
  unverified: "내부 상태 미확인",
};

const unverifiedDefaults = [
  "대상 프로그램이 응답·통보를 실제 수신하고 처리했는지",
  "주문내역·잔고를 내부 기록과 비교했는지",
  "신규 주문 차단 플래그가 작동했는지",
  "프로그램이 BROKEN으로 전환되거나 종료됐는지",
];

/** 현재 원장과 판정 경계의 상태, 통신 관측과 내부 미확인을 나누어 표시한다. */
export function AssessmentPanel({ run }: { run: RunView }) {
  const assessment = run.assessment;
  const outcome = assessment?.outcome;
  const observability = run.observability;
  const normalCase = run.spec.case_id.startsWith("normal");
  const boundaryTitle = assessment?.observation_complete
    ? "관찰 마감 당시 포지션"
    : "현재까지의 판정 포지션";
  const facts = Array.isArray(assessment?.observable_facts)
    ? assessment.observable_facts.filter((item): item is Record<string, unknown> => !!item && typeof item === "object").filter(item => !normalCase || item.id !== "fault")
    : [];
  const unverified = observability?.unverified?.length
    ? observability.unverified.map(item => item.title)
    : Array.isArray(assessment?.unverified_claims)
      ? assessment.unverified_claims.filter((item): item is string => typeof item === "string")
      : unverifiedDefaults;

  return (
    <div className="assessment-explanation">
      <section className="panel">
        <div className="compact-heading">
          <h3><Icon name="shield" size={17} />판정과 별도로 확인하는 처리 결과</h3>
          <Badge variant="neutral">서버 관측 범위</Badge>
        </div>
        <div className="panel-body compact">
          <div className="outcome-grid">
            {[
              ["포지션", outcome?.position_result],
              ["주문 정리", outcome?.order_result],
              ["후속 접수", normalCase ? "not_applicable" : !run.fault.triggered ? "fault_not_triggered" : outcome?.follow_up],
              ["프로그램 내부", outcome?.internal_state || "unverified"],
            ].map(([label, value]) => (
              <div className="outcome-item" key={label}>
                <span>{label}</span>
                <strong>{value ? outcomeLabels[value] || value : "관측 대기"}</strong>
              </div>
            ))}
          </div>
          <p>{outcome?.message || assessment?.message || "서버의 판정 결과를 기다립니다."}</p>
          <Notice>
            ‘추가 접수 미관측’은 장애 뒤 추가로 접수 확정된 주문이 없다는 뜻입니다. 거절·접수 전 유실 요청이 있었는지는 사건 시간표에서 별도로 확인해야 하며, 내부 차단·안전한 중단의 증명이 아닙니다.
            ‘주문 접수 없음’과 ‘초기 포지션 유지’도 진입 후 복구한 결과와 구분합니다.
          </Notice>
          {assessment?.open_orders_at_deadline !== undefined && (
            <p className="inline-help">판정 경계의 대상 미체결 주문: {assessment.open_orders_at_deadline}개 · 관찰시간 완료: {assessment.observation_complete ? "예" : "아니오"}</p>
          )}
        </div>
      </section>

      {(assessment?.positions_at_deadline || assessment?.target_positions) && (
        <div className="ledger-grid comparison-grid">
          <Ledger title="현재 포지션 원장" icon="grid" data={run.ledger?.positions} kind="positions" />
          <Ledger title={boundaryTitle} icon="clock" data={assessment.positions_at_deadline} kind="positions" />
          <Ledger title="선언한 목표 포지션" icon="grid" data={assessment.target_positions} kind="positions" />
        </div>
      )}
      <section className="panel">
        <div className="compact-heading"><h3><Icon name="activity" size={17} />관측한 사실 · 확인하지 못한 것</h3></div>
        <div className="observability-grid panel-body compact">
          <div>
            <h4>현재까지 서버에 기록된 통신</h4>
            {observability?.facts?.length ? (
              <ul className="fact-list">
                {observability.facts.map(fact => (
                  <li key={fact.id}>
                    <span>{fact.title}</span>
                    <Badge variant={fact.observed ? "green" : "neutral"}>{fact.observed ? `${fact.count}건 관측` : "미관측"}</Badge>
                    {!!fact.evidence_ids?.length && <small title={fact.evidence_ids.join(", ")}>근거 {fact.evidence_ids.length}건 · 사건 시간표에서 확인</small>}
                  </li>
                ))}
              </ul>
            ) : <p className="subtle">아직 통신 관측 요약이 없습니다. 사건 시간표를 확인하세요.</p>}
            {facts.length > 0 && <><h4 className="facts-heading">판정 경계의 원장 조건</h4><ul className="fact-list">{facts.map((fact, index) => <li key={String(fact.id || index)}><span>{String(fact.message || fact.id || "")}</span><Badge variant={fact.confirmed === true ? "green" : "neutral"}>{fact.confirmed === true ? "충족" : "미충족"}</Badge></li>)}</ul></>}
          </div>
          <div>
            <h4>요청·원장만으로 확인할 수 없는 것</h4>
            <ul className="unverified-list">{unverified.map((title, index) => <li key={index}><span>{title}</span><Badge variant="neutral">미확인</Badge></li>)}</ul>
            <p className="inline-help">구독·조회·송신 시도는 볼 수 있지만, 그 정보를 내부 판단에 사용했는지는 별도 관측이 필요합니다.</p>
          </div>
        </div>
        <div className="assessment-scope">{observability?.scope || "로컬 시험 서버의 수신 요청과 가상 원장에 한정됩니다. 실제 NH 장애 원인을 판정하지 않습니다."} 통신 집계는 현재까지의 기록이며 마감 당시 판정과 시점이 다를 수 있습니다.</div>
      </section>
    </div>
  );
}
