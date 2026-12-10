// 실제 HTTP나 주문 없이 지연된 선택과 최신 입력 편집의 경합을 검사한다.
const assert = require("node:assert/strict");
const {test} = require("node:test");
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const ts = require("typescript");
const cache = new Map();
function load(name) {
  if (cache.has(name)) return cache.get(name).exports;
  const file = path.join(__dirname, "../src", name + ".ts");
  const code = ts.transpileModule(fs.readFileSync(file, "utf8"), {
    compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022}
  }).outputText;
  const module = {exports: {}}; cache.set(name, module);
  const localRequire = id => id.startsWith("./") ? load(id.slice(2)) : require(id);
  vm.runInThisContext("(function(require,module,exports){" + code + "\n})", {filename: file})(localRequire, module, module.exports);
  return module.exports;
}
const {initialForm, newInstrument, newIntent} = load("form");
const {applyInstrumentSelection} = load("instrumentForm");
const instrument = (symbol, account = "my-account") => ({...newInstrument(), account_id: account,
  symbol, name: "시험 " + symbol, tick_size: "1", multiplier: "10", last: "100", bid: "99", ask: "101",
  initial_position: "2", orderable_quantity: "20", last_trade_date: "2031-12-10", bars: "[]"});
const setup = () => ({...initialForm(), title: "편집 경합", accounts: [{account_id: "my-account", market: "domestic"}],
  instruments: [instrument("CODE-A"), instrument("CODE-B")], intents: [
    {...newIntent(), account_id: "my-account", symbol: "CODE-A", side: "BUY", quantity: "1"},
    {...newIntent(), account_id: "my-account", symbol: "CODE-B", side: "SELL", quantity: "1"}]});
const entry = (symbol = "CODE-A") => ({market: "domestic", symbol, name: "보관된 이름", exchange: "",
  tick_size: null, multiplier: "10"});

test("늦은 선택을 반영해도 현재 종목 가격과 다른 행·주문 편집을 보존한다", () => {
  const original = setup(), expected = {...original.instruments[0]};
  const latest = {...original, instruments: original.instruments.map((row, i) => ({...row, last: i === 0 ? "200" : "300"})),
    intents: original.intents.map((intent, i) => ({...intent, quantity: i === 0 ? "4" : "5"}))};
  const result = applyInstrumentSelection(latest, 0, entry(), expected);
  assert.equal(result.instruments[0].last, "200");
  assert.equal(result.instruments[1].last, "300");
  assert.equal(result.intents[0].quantity, "4");
  assert.equal(result.intents[1].quantity, "5");
  assert.equal(original.instruments[0].last, "100");
});

test("식별값을 바꾼 뒤 도착한 응답은 수정 중인 종목을 덮지 않는다", () => {
  for (const field of ["symbol", "name", "account_id", "market", "exchange"]) {
    const value = setup(), expected = {...value.instruments[0]};
    value.instruments[0] = {...value.instruments[0], [field]: field === "market" ? "overseas" : "changed"};
    assert.deepEqual(applyInstrumentSelection(value, 0, entry(), expected), {}, field);
  }
});

test("종목을 실제로 바꾼 선택은 이전 종목 시험값을 옮기지 않는다", () => {
  const value = setup(), expected = {...value.instruments[0]};
  const result = applyInstrumentSelection(value, 0, entry("CODE-C"), expected);
  assert.equal(result.instruments[0].symbol, "CODE-C");
  assert.equal(result.instruments[0].account_id, "my-account");
  for (const key of ["last", "bid", "ask", "initial_position", "orderable_quantity", "last_trade_date", "bars"])
    assert.equal(result.instruments[0][key], "", key);
  assert.equal(result.intents[0].symbol, "CODE-C");
  assert.equal(result.intents[1].symbol, "CODE-B");
});

test("아직 선택하지 않은 진입과 다른 계좌의 같은 코드는 연결하지 않는다", () => {
  const value = setup(), expected = {...value.instruments[0]};
  value.intents.push(newIntent(), {...newIntent(), symbol: "CODE-A", account_id: "other", side: "BUY", quantity: "2"});
  const result = applyInstrumentSelection(value, 0, entry("CODE-C"), expected);
  assert.equal(result.intents[2].symbol, "");
  assert.equal(result.intents[3].symbol, "CODE-A");
});

test("삭제된 행 또는 계좌 시장과 다른 응답은 적용하지 않는다", () => {
  const value = setup(), expected = {...value.instruments[0]};
  assert.deepEqual(applyInstrumentSelection(value, 9, entry(), expected), {});
  assert.deepEqual(applyInstrumentSelection(value, 0, {...entry(), market: "overseas"}, expected), {});
});
