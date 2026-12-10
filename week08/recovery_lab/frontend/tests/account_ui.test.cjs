// 다른 계좌의 같은 종목을 보존하고, 입력 UI가 관측·실행 설정을 혼동하지 않는지 검사한다.
const assert = require("node:assert/strict");
const {test} = require("node:test");
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const ts = require("typescript"), React = require("react"), {renderToStaticMarkup} = require("react-dom/server");
const cache = new Map();
function load(name) {
  if (cache.has(name)) return cache.get(name).exports;
  const base = path.join(__dirname, "../src", name);
  const file = fs.existsSync(base + ".ts") ? base + ".ts" : base + ".tsx";
  const code = ts.transpileModule(fs.readFileSync(file, "utf8"), {compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX}}).outputText;
  const module = {exports: {}}; cache.set(name, module);
  const localRequire = id => id === "./api" ? {request: () => {throw new Error("입력 렌더링은 주문·조회 API를 실행하지 않음");}}
    : id.startsWith("./") ? load(id.slice(2)) : require(id);
  vm.runInThisContext("(function(require,module,exports){" + code + "\n})", {filename: file})(localRequire, module, module.exports);
  return module.exports;
}
const {initialForm, newInstrument} = load("form");
const {accountInUse, accountNameError, editAccount, instrumentForAccounts, selectInstrumentAccount} = load("accountForm");
function fixture() {
  return {...initialForm(), accounts: [{account_id: "A", market: "domestic"}, {account_id: "B", market: "domestic"}],
    instruments: ["A", "B"].map(account_id => ({...newInstrument(), account_id, symbol: "SAME", name: "시험 선물", tick_size: "1", multiplier: "10", last: "100", initial_position: "2"})),
    intents: ["A", "B"].map(account_id => ({account_id, symbol: "SAME", side: "BUY", quantity: "1"}))};
}
test("계좌 이름 변경은 다른 계좌의 같은 종목과 주문을 바꾸지 않는다", () => {
  const form = fixture(), next = {...form, ...editAccount(form, 0, {account_id: "RENAMED"})};
  assert.equal(next.instruments[0].account_id, "RENAMED");
  assert.equal(next.intents[0].account_id, "RENAMED");
  assert.deepEqual(next.instruments[1], form.instruments[1]);
  assert.deepEqual(next.intents[1], form.intents[1]);
});
test("계좌 시장 변경 시 이전 시장의 종목·시세·보유를 새 시장으로 옮기지 않는다", () => {
  const form = fixture(), next = {...form, ...editAccount(form, 0, {market: "overseas"})};
  assert.equal(next.instruments[0].market, "overseas");
  for (const key of ["symbol", "name", "tick_size", "multiplier", "last", "initial_position"]) assert.equal(next.instruments[0][key], "");
  assert.equal(next.intents[0].symbol, "");
  assert.deepEqual(next.instruments[1], form.instruments[1]);
});
test("중복 별칭과 사용 중 계좌의 빈 이름은 확정하지 않아 두 계좌의 보유가 합쳐지지 않는다", () => {
  const form = fixture();
  assert.ok(accountNameError(form, 0, " B "));
  assert.ok(accountNameError(form, 0, ""));
  assert.deepEqual(editAccount(form, 0, {account_id: "B"}), {});
  assert.deepEqual(editAccount(form, 0, {account_id: ""}), {});
  assert.deepEqual(form.instruments.map(item => [item.account_id, item.initial_position]), [["A", "2"], ["B", "2"]]);
});
test("새 종목의 계좌는 사용자가 이름을 정한 유일한 계좌가 있을 때만 연결한다", () => {
  assert.equal(instrumentForAccounts([{account_id: "", market: "domestic"}]).account_id, "");
  assert.equal(instrumentForAccounts(fixture().accounts).account_id, "");
  const row = instrumentForAccounts([{account_id: "MY-ACCOUNT", market: "overseas"}]);
  assert.equal(row.account_id, "MY-ACCOUNT"); assert.equal(row.market, "overseas"); assert.equal(row.symbol, "");
});
test("사용 중인 계좌를 식별하고 계좌 선택으로 연결한 예상 주문만 갱신한다", () => {
  const form = fixture();
  assert.equal(accountInUse(form, "A"), true); assert.equal(accountInUse(form, ""), false);
  const next = {...form, ...selectInstrumentAccount(form, 0, "B")};
  assert.equal(next.instruments[0].account_id, "B");
  assert.equal(next.intents[0].account_id, "B");
  assert.deepEqual(next.intents[1], form.intents[1]);
});

function renderDesign(case_id) {
  const {DesignForm} = load("DesignForm");
  const item = {id: case_id, title: "시험", description: "사용자 입력 시험", min_intents: 1, max_intents: 16, allowed_goals: ["restore_initial"]};
  return renderToStaticMarkup(React.createElement(DesignForm, {form: {...fixture(), case_id}, selectedCase: item, cases: [item],
    errors: [], busy: "", updateForm() {}, updateInstrument() {}, chooseCase() {}, previewRun: async () => {}, readBars: async () => {}, onHelp() {}}));
}
test("정상 시험 UI는 계좌 선택·선택적 만기·CSV 안내를 제공하고 응답 지연 입력을 숨긴다", () => {
  const html = renderDesign("normal_round_trip");
  assert.ok(html.includes("시험 계좌 목록"));
  assert.ok(html.includes("사용할 시험 계좌"));
  assert.ok(html.includes("현재가 응답의 추가 정보"));
  assert.ok(html.includes("JSON · CSV 파일 불러오기"));
  assert.ok(html.includes('accept="application/json,text/csv,.json,.csv"'));
  assert.ok(!html.includes("선택 응답을 늦출 시간"));
  assert.ok(!html.includes("내 프로그램의 응답 대기 한도</span>"));
});
test("응답 불명 시험은 타임아웃이 대상 프로그램에 별도로 적용돼야 함을 설명한다", () => {
  const html = renderDesign("accepted_response_lost");
  assert.ok(html.includes("선택 응답을 늦출 시간"));
  assert.ok(html.includes("이 화면이 실행 옵션을 바꾸지는 않습니다"));
  assert.ok(html.includes("프로그램이 1초만 기다리고 서버가 5초 늦추면"));
});
test("코드·이름 입력 렌더링만으로 보관 종목을 임의 선택하거나 서버를 호출하지 않는다", () => {
  const {InstrumentIdentity} = load("InstrumentIdentity");
  let applied = 0;
  const html = renderToStaticMarkup(React.createElement(InstrumentIdentity, {item: newInstrument(), label: "종목 1", onChange() {}, onApply() {applied++;}}));
  assert.ok(html.includes("보관 목록의 정확한 코드를 조회"));
  assert.equal(applied, 0);
});
