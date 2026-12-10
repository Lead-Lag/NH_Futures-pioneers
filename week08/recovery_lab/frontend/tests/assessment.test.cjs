// 서버·브라우저 없이 실제 결과 컴포넌트를 렌더링해 과장된 판정 문구를 검사한다.
const assert = require("node:assert/strict");
const {test} = require("node:test");
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const ts = require("typescript"), React = require("react"), {renderToStaticMarkup} = require("react-dom/server");
const cache = new Map();
function load(name) {
  if (cache.has(name)) return cache.get(name).exports;
  const file = path.resolve(__dirname, "../src", name + ".tsx");
  const code = ts.transpileModule(fs.readFileSync(file, "utf8"), {compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX}}).outputText;
  const module = {exports: {}}; cache.set(name, module);
  const localRequire = id => id.startsWith("./") ? load(id.slice(2)) : require(id);
  vm.runInThisContext("(function(require,module,exports){" + code + "\n})", {filename: file})(localRequire, module, module.exports);
  return module.exports;
}
const {AssessmentPanel} = load("AssessmentPanel");
const view = () => ({id: "local-test", state: "OBSERVING", spec: {case_id: "accepted_response_lost"}, fault: {triggered: true}, ledger: {positions: {"desk::USER": 0}, orders: []}, assessment: {observation_complete: true, positions_at_deadline: {"desk::USER": 1}, target_positions: {"desk::USER": 0}, open_orders_at_deadline: 1, outcome: {position_result: "unresolved_exposure", order_result: "open_orders", follow_up: "no_additional_orders_observed", internal_state: "unverified", message: "마감 당시 잔여 노출"}, observable_facts: [{id: "goal", confirmed: false, message: "목표 포지션"}]}, observability: {facts: [{id: "order_history_requests", title: "주문내역 조회 요청 수신", observed: true, count: 2, evidence_ids: ["local-test:1"]}], unverified: [{id: "new_orders_blocked", title: "내부 신규 주문 차단 여부", status: "unverified"}], scope: "로컬 통신 관측"}});
const render = value => renderToStaticMarkup(React.createElement(AssessmentPanel, {run: value}));

test("현재·마감·목표를 동시에 보여 늦은 복구와 판정을 구분한다", () => {
  const html = render(view());
  assert.ok(html.includes("현재 포지션 원장"));
  assert.ok(html.includes("관찰 마감 당시 포지션"));
  assert.ok(html.includes("선언한 목표 포지션"));
  assert.ok(html.includes("미해결 노출"));
});
test("추가 접수 미관측을 내부 차단 성공으로 표시하지 않는다", () => {
  const html = render(view());
  assert.ok(html.includes("장애 후 추가 접수 미관측"));
  assert.ok(html.includes("거절·접수 전 유실 요청"));
  assert.ok(html.includes("내부 상태 미확인"));
  assert.ok(html.includes("내부 신규 주문 차단 여부"));
  assert.ok(!html.includes("차단 성공"));
});
test("정상 사례에는 장애 후 행동을 해당 없음으로 표시한다", () => {
  const value = view(); value.spec.case_id = "normal_round_trip"; value.fault.triggered = false;
  value.assessment.observable_facts.push({id: "fault", confirmed: false, message: "선택 장애의 실제 발동 여부"});
  const html = render(value);
  assert.ok(html.includes("정상 사례 · 해당 없음"));
  assert.ok(!html.includes("선택 장애의 실제 발동 여부"));
});
test("진입하지 않은 초기 유지 상태를 복구 완료라고 부르지 않는다", () => {
  const value = view(); value.assessment.outcome.position_result = "initial_unchanged";
  const html = render(value);
  assert.ok(html.includes("초기 포지션 유지(복구 아님)"));
  assert.ok(!html.includes("초기 포지션 복원"));
});
