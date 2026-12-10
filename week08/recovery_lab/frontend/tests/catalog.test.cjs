// 마스터 선택이 거래 사실을 임의로 생성하거나 이전 종목의 값을 옮기지 않는지 검사한다.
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
  const localRequire = id => id === "./api" ? {request: () => {throw new Error("선택 전 HTTP 호출 없음");}}
    : id.startsWith("./") ? load(id.slice(2)) : require(id);
  vm.runInThisContext("(function(require,module,exports){" + code + "\n})", {filename: file})(localRequire, module, module.exports);
  return module.exports;
}
const {newInstrument} = load("form");
const {applyMasterInstrument} = load("catalogForm");
const entry = overrides => ({id: "domestic:MASTER-A", market: "domestic", symbol: "MASTER-A", name: "보관된 선물",
  english_name: "Master future", exchange: "", category: "stock_futures", tick_size: null,
  multiplier: "10", expiry_raw: "20311210", expiry_information: "최종 거래일 대응 확인 필요", realtime_symbol: "MASTER-A", ...overrides});

test("마스터를 선택해도 계좌·가격·잔고·최종 거래일이 자동 생성되지 않는다", () => {
  const selected = applyMasterInstrument(newInstrument(), entry());
  for (const key of ["account_id", "last", "bid", "ask", "initial_position", "orderable_quantity", "last_trade_date", "bars"]) assert.equal(selected[key], "", key);
  assert.equal(selected.symbol, "MASTER-A");
});
test("국내 소수점·만기로 틱과 최종 거래일을 추정하지 않는다", () => {
  const selected = applyMasterInstrument(newInstrument(), entry());
  assert.equal(selected.tick_size, "");
  assert.equal(selected.multiplier, "10");
  assert.equal(selected.last_trade_date, "");
});
test("해외 원문 틱만 적용하고 틱가치로 승수를 만들지 않는다", () => {
  const selected = applyMasterInstrument(newInstrument(), entry({market: "overseas", exchange: "FUSER", tick_size: ".25", multiplier: null}));
  assert.equal(selected.tick_size, ".25");
  assert.equal(selected.multiplier, "");
  assert.equal(selected.exchange, "FUSER");
});
test("다른 종목을 선택하면 종전 가격·봉·보유를 새 종목으로 옮기지 않는다", () => {
  const current = {...newInstrument(), account_id: "MY-DESK", symbol: "OLD", name: "이전 종목", last: "100", bid: "99", ask: "101",
    tick_size: "1", multiplier: "100", initial_position: "3", orderable_quantity: "9", last_trade_date: "2031-12-01", bars: "[]"};
  const selected = applyMasterInstrument(current, entry());
  assert.equal(selected.account_id, "MY-DESK");
  assert.equal(selected.symbol, "MASTER-A");
  for (const key of ["last", "bid", "ask", "tick_size", "initial_position", "orderable_quantity", "last_trade_date", "bars"]) assert.equal(selected[key], "", key);
});
test("같은 종목을 선택하면 사용자가 직접 입력한 부족한 계약 정보는 보존한다", () => {
  const current = {...newInstrument(), account_id: "DESK", symbol: "MASTER-A", tick_size: "0.5", initial_position: "-2"};
  const selected = applyMasterInstrument(current, entry());
  assert.equal(selected.tick_size, "0.5");
  assert.equal(selected.initial_position, "-2");
});
test("목록에 추가 가격 필드가 있어도 시험 가격으로 복사하지 않는다", () => {
  const selected = applyMasterInstrument(newInstrument(), entry({last: "999", initial_position: 8, last_trade_date: "2031-12-10",
    apply_values: {last: "999", initial_position: 8, last_trade_date: "2031-12-10"}}));
  assert.equal(selected.last, "");
  assert.equal(selected.initial_position, "");
  assert.equal(selected.last_trade_date, "");
});
test("첫 화면은 목록을 닫고 직접 입력을 유지하며 자동 선택을 하지 않는다", () => {
  let selections = 0;
  const {InstrumentCatalog} = load("InstrumentCatalog");
  const html = renderToStaticMarkup(React.createElement(InstrumentCatalog, {market: "domestic", label: "종목 1", onApply: () => selections++}));
  assert.ok(html.includes("마스터에서 종목 찾기"));
  assert.ok(html.includes('aria-expanded="false"'));
  assert.equal(selections, 0);
});
