// 실제 화면 컴포넌트와 표시용 집계를 검사한다. 서버 판정·원장은 수정하지 않는다.
const assert = require("node:assert/strict");
const { test } = require("node:test");
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const ts = require("typescript"), React = require("react"), { renderToStaticMarkup } = require("react-dom/server");
const cache = new Map();
function load(name) {
  if (cache.has(name)) return cache.get(name).exports;
  const stem = path.resolve(__dirname, "../src", name);
  const file = [stem + ".tsx", stem + ".ts"].find(p => fs.existsSync(p));
  const code = ts.transpileModule(fs.readFileSync(file, "utf8"), { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText;
  const module = { exports: {} }; cache.set(name, module);
  const localRequire = id => id.startsWith("./") ? load(id.slice(2)) : require(id);
  vm.runInThisContext("(function(require,module,exports){" + code + "\n})", { filename: file })(localRequire, module, module.exports);
  return module.exports;
}
const { describePlanProgress } = load("planProgressData");
const { PlanProgress } = load("PlanProgress");
const view = () => ({ id: "run", state: "FINISHED", verdict: "FAIL", spec: {
  case_id: "history_visibility_delayed", instruments: [
    { account_id: "desk", symbol: "H", name: "하이닉스" },
    { account_id: "desk", symbol: "S", name: "삼성전자" },
  ], intents: [
    { account_id: "desk", symbol: "H", side: "SELL", quantity: 1 },
    { account_id: "desk", symbol: "S", side: "BUY", quantity: 1 },
  ], }, ledger: { orders: [{ symbol: "S", side: "BUY", filled: 999 }] } });
const check = ids => ({ id: "plan_exercised", verdict: "FAIL", evidence_ids: ids, message: "서버의 판정 설명" });
const fill = (seq, symbol = "H", side = "SELL", quantity = 1, extra = {}) => ({
  id: `run:${seq}`, run_id: "run", seq, kind: "order.filled", data: {
    order: { account_id: "desk", symbol, side, owner: "target", filled: 99, ...extra },
    execution: { id: `E${seq}`, quantity },
  },
});
const render = (run, item, events) => renderToStaticMarkup(React.createElement(PlanProgress, { run, check: item, events }));

test("실패 근거의 성공한 첫 체결과 누락된 후속 진입을 함께 보여준다", () => {
  const run = view(), item = check(["run:43"]), events = [fill(43)];
  const value = describePlanProgress(run, item, events);
  assert.deepEqual(value.rows.map(r => [r.filled, r.required, r.missing]), [[1, 1, 0], [0, 1, 1]]);
  assert.match(value.summary, /삼성전자 매수 0\/1 — 삼성전자 진입 누락/);
  const html = render(run, item, events);
  for (const text of ["필요 체결", "실제 체결", "수량 충족", "1계약 부족", "성공한 체결도 포함", "현재 보유나 마감 뒤 체결"]) assert.ok(html.includes(text), text);
});
test("현재 원장·근거 밖의 늦은 체결·청산·외부 주문은 누락을 지우지 않는다", () => {
  const value = describePlanProgress(view(), check(["run:43"]), [
    fill(43), fill(44, "S", "BUY"), fill(45, "H", "BUY"), fill(46, "S", "BUY", 1, { owner: "injected_external" }),
  ]);
  assert.equal(value.rows[1].filled, 0);
  const external = describePlanProgress(view(), check(["run:46"]), [fill(46, "S", "BUY", 1, { owner: "injected_external" })]);
  assert.equal(external.rows[1].filled, 0);
});
test("부분체결 증가분을 합산하고 중복 근거·같은 사건의 숫자 별칭은 한 번만 센다", () => {
  const run = view(); run.spec.intents[0].quantity = 3;
  const value = describePlanProgress(run, check(["run:43", "43", "run:43", "run:44"]), [fill(43), fill(44)]);
  assert.equal(value.rows[0].filled, 2);
  assert.equal(value.rows[0].missing, 1);
});
test("같은 코드라도 계좌·방향이 다른 체결은 합산하지 않는다", () => {
  const value = describePlanProgress(view(), check(["run:43", "run:44"]), [
    fill(43, "H", "SELL", 1, { account_id: "other" }), fill(44, "H", "BUY"),
  ]);
  assert.equal(value.rows[0].filled, 0);
});
test("미수신 근거 사건은 실제 체결 0으로 추정하지 않는다", () => {
  const item = check(["run:43", "run:999"]);
  const value = describePlanProgress(view(), item, [fill(43)]);
  assert.equal(value.available, false);
  assert.equal(value.missingEvidenceCount, 1);
  assert.ok(value.rows.every(r => r.filled === null));
  assert.ok(render(view(), item, [fill(43)]).includes("근거 확인 중"));
});
test("실험 전환 중 이전 실험의 같은 순번 사건을 새 근거로 쓰지 않는다", () => {
  const event = fill(43); event.run_id = "previous"; event.id = "previous:43";
  assert.equal(describePlanProgress(view(), check(["43"]), [event]).available, false);
});
test("미제공 근거 목록과 명시적인 빈 목록을 구분한다", () => {
  assert.equal(describePlanProgress(view(), check(undefined), []).available, false);
  const empty = describePlanProgress(view(), check([]), []);
  assert.equal(empty.available, true);
  assert.deepEqual(empty.rows.map(r => r.filled), [0, 0]);
});
test("NOT_EXERCISED는 범위 내 체결 0을 실제 전체 주문 없음이나 진입 실패로 단정하지 않는다", () => {
  const item = check([]); item.verdict = "NOT_EXERCISED";
  const value = describePlanProgress(view(), item, [fill(43), fill(44, "S", "BUY")]);
  assert.match(value.summary, /시작 제한 안에서/);
  assert.doesNotMatch(value.summary, /진입 누락/);
  assert.ok(render(view(), item, []).includes("1계약 미확인"));
});
test("진행 중 부족한 진입을 완료된 실패처럼 표시하지 않는다", () => {
  const item = check(["run:43"]); item.verdict = "PENDING";
  const html = render(view(), item, [fill(43)]);
  assert.ok(html.includes("체결 대기"));
  assert.ok(!html.includes("진입 누락"));
});
test("다리 거절 사례는 앞선 진입만 체결을 요구하고 거절 대상은 누락으로 부르지 않는다", () => {
  const run = view(); run.spec.case_id = "second_leg_rejected_restore";
  const item = check(["run:43", "run:44"]); item.verdict = "PASS";
  const events = [fill(43), { id: "run:44", run_id: "run", seq: 44, kind: "order.rejected", data: { code: "SECOND_LEG_REJECTED" } }];
  const value = describePlanProgress(run, item, events);
  assert.equal(value.rows[1].required, null);
  assert.ok(render(run, item, events).includes("거절 대상 · 체결 불필요"));
  assert.doesNotMatch(value.summary, /삼성전자 진입 누락/);
});
test("접수 전 유실 사례는 체결 0이어도 전량 진입 미완료라고 설명하지 않는다", () => {
  const run = view(); run.spec.case_id = "request_lost_before_acceptance";
  const item = check(["run:43"]); item.verdict = "PASS";
  const events = [{ id: "run:43", run_id: "run", seq: 43, kind: "request.not_committed", data: {} }];
  const value = describePlanProgress(run, item, events);
  assert.ok(value.rows.every(r => r.required === null));
  assert.match(value.summary, /전량 체결을 요구하지 않습니다/);
  assert.doesNotMatch(value.summary, /진입 누락/);
});
test("표시는 사용자 이름을 이스케이프하고 원본 판정·입력을 변경하지 않는다", () => {
  const run = view(); run.spec.instruments[0].name = "<script>danger</script>";
  const item = check(["run:43"]), before = JSON.stringify({ run, item });
  const html = render(run, item, [fill(43)]);
  assert.ok(html.includes("&lt;script&gt;"));
  assert.ok(!html.includes("<script>"));
  assert.equal(JSON.stringify({ run, item }), before);
});
