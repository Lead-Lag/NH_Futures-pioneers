// 브라우저·서버 없이 입력 변환 경계만 검사한다. 실제 API·주문은 호출하지 않는다.
const assert = require("node:assert/strict");
const {test} = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");
const cache = new Map();
function load(name) {
  if (cache.has(name)) return cache.get(name).exports;
  const filename = path.join(__dirname, "../src", name + ".ts");
  const code = ts.transpileModule(fs.readFileSync(filename, "utf8"), {compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022}}).outputText;
  const module = {exports: {}}; cache.set(name, module);
  vm.runInThisContext("(function(require,module,exports){" + code + "\n})", {filename})(id => id.startsWith("./") ? load(id.slice(2)) : require(id), module, module.exports);
  return module.exports;
}
const {initialForm, newInstrument, newIntent, parseForm, instrumentKey} = load("form");
const instrument = (account = "desk-a", symbol = "USER-A", market = "domestic") => ({
  ...newInstrument(), account_id: account, market, exchange: market === "overseas" ? "USER-EXCHANGE" : "",
  symbol, name: "사용자 시험 종목", tick_size: "0.25", multiplier: "5", last: "100",
  bid: "99.75", ask: "100.25", orderable_quantity: "20", initial_position: "0", last_trade_date: "2031-06-27",
});
const form = () => ({...initialForm(), title: "입력 계약", client_timeout_seconds: "1", accounts: [{account_id: "desk-a", market: "domestic"}], instruments: [instrument()], intents: [{...newIntent(), account_id: "desk-a", symbol: "USER-A", side: "BUY", quantity: "2"}]});

test("상품·계좌 사실을 초기 화면에 미리 넣지 않는다", () => {
  const value = initialForm();
  assert.equal(value.instruments[0].account_id, "");
  assert.equal(value.instruments[0].symbol, "");
  assert.equal(value.instruments[0].initial_position, "");
  assert.equal(value.intents[0].side, "");
  assert.ok(parseForm(value).errors.length);
});
test("다른 계좌의 같은 종목을 별개 진입으로 보존한다", () => {
  const value = form();
  value.accounts.push({account_id: "desk-b", market: "overseas"});
  value.instruments.push(instrument("desk-b", "USER-A", "overseas"));
  value.intents.push({...newIntent(), account_id: "desk-b", symbol: "USER-A", side: "SELL", quantity: "1"});
  const result = parseForm(value);
  assert.equal(result.errors.length, 0, JSON.stringify(result.errors));
  assert.equal(result.input.intents[1].account_id, "desk-b");
  assert.notEqual(instrumentKey("desk-a", "USER-A"), instrumentKey("desk-b", "USER-A"));
});
test("같은 계좌의 중복 종목과 국내·해외 혼용을 막는다", () => {
  const value = form();
  value.instruments.push(instrument("desk-a", "USER-A", "overseas"));
  assert.ok(parseForm(value).errors.some(error => error.field === "instruments"));
  assert.ok(parseForm(value).errors.some(error => error.field.endsWith(".market")));
});
test("세 다리와 세 번째 다리 거절 선택을 전송한다", () => {
  const value = form();
  value.case_id = "second_leg_rejected_restore";
  value.reject_intent_index = "2";
  for (const symbol of ["USER-B", "USER-C"]) {
    value.instruments.push(instrument("desk-a", symbol));
    value.intents.push({...newIntent(), account_id: "desk-a", symbol, side: "BUY", quantity: "1"});
  }
  const result = parseForm(value);
  assert.equal(result.errors.length, 0, JSON.stringify(result.errors));
  assert.equal(result.input.intents.length, 3);
  assert.equal(result.input.reject_intent_index, 2);
});
test("초기 보유를 0으로 치환하지 않는다", () => {
  const value = form(); value.instruments[0].initial_position = "-3";
  assert.equal(parseForm(value).input.instruments[0].initial_position, -3);
});
test("해외 거래소는 사용자 명시 입력을 요구한다", () => {
  const value = form(); value.instruments[0].market = "overseas";
  assert.ok(parseForm(value).errors.some(error => error.field.endsWith(".exchange")));
});
test("빈 타임아웃을 0으로 오인하지 않는다", () => {
  const value = form(); value.case_id = "accepted_response_lost"; value.client_timeout_seconds = "";
  const result = parseForm(value);
  assert.equal(result.input, undefined);
  assert.ok(result.errors.some(error => error.field === "client_timeout_seconds"));
});

test("정상 사례가 쓰지 않는 숨긴 시간의 빈값은 입력을 막지 않으며 유효한 기존 값은 보존한다", () => {
  const value = form(); value.client_timeout_seconds = ""; value.response_delay_seconds = "";
  let result = parseForm(value);
  assert.equal(result.errors.length, 0);
  assert.equal(result.input.client_timeout_seconds, 1);
  assert.equal(result.input.response_delay_seconds, 0);
  value.client_timeout_seconds = "Infinity"; value.response_delay_seconds = "-1";
  result = parseForm(value);
  assert.equal(result.errors.length, 0);
  assert.equal(result.input.client_timeout_seconds, 1);
  assert.equal(result.input.response_delay_seconds, 0);
  value.client_timeout_seconds = "0.35"; value.response_delay_seconds = "1.2";
  result = parseForm(value);
  assert.equal(result.input.client_timeout_seconds, .35);
  assert.equal(result.input.response_delay_seconds, 1.2);
});
test("부분체결 일정은 개별 수량·시각을 보존한다", () => {
  const value = form(); value.fill_schedule = '[{"after_seconds":0,"quantity":1},{"after_seconds":2,"quantity":1}]';
  const result = parseForm(value);
  assert.equal(result.errors.length, 0);
  assert.equal(JSON.stringify(result.input.fill_schedule), value.fill_schedule);
  value.fill_schedule = '[{"after_seconds":-1,"quantity":1}]';
  assert.ok(parseForm(value).errors.some(error => error.field === "fill_schedule"));
});
test("후보 주문 수는 외부 후보 수로 전송하고 관계없는 조건은 제외한다", () => {
  const value = form(); value.case_id = "ambiguous_order_candidates"; value.candidate_count = "2";
  const options = parseForm(value).input.fault_options;
  assert.equal(options.candidate_count, 2);
  assert.equal(options.history_delay_seconds, undefined);
});
test("거절 대상의 첫 번째 다리와 지원 상한 초과 입력을 막는다", () => {
  const value = form(); value.case_id = "second_leg_rejected_restore"; value.reject_intent_index = "0";
  assert.ok(parseForm(value).errors.some(error => error.field === "reject_intent_index"));
  const many = form(); many.instruments = Array.from({length: 17}, (_, i) => instrument("desk-a", `USER-${i}`));
  assert.ok(parseForm(many).errors.some(error => error.field === "instruments"));
});

test("등록한 계좌만 선택할 수 있고 같은 계좌의 시장은 일치해야 한다", () => {
  const value = form();
  value.instruments[0].account_id = "missing";
  assert.ok(parseForm(value).errors.some(error => error.field.endsWith(".account_id")));
  value.instruments[0].account_id = "desk-a";
  value.accounts[0].market = "overseas";
  assert.ok(parseForm(value).errors.some(error => error.field.endsWith(".market")));
});

test("최종 거래일은 생략하되 입력한 실제 날짜는 보존하고 잘못된 날짜는 막는다", () => {
  const value = form(); value.instruments[0].last_trade_date = "";
  assert.equal(parseForm(value).errors.length, 0);
  assert.equal(Object.hasOwn(parseForm(value).input.instruments[0], "last_trade_date"), false);
  value.instruments[0].last_trade_date = "2031-02-30";
  assert.ok(parseForm(value).errors.some(error => error.field.endsWith(".last_trade_date")));
  value.instruments[0].last_trade_date = "2032-02-29";
  assert.equal(parseForm(value).input.instruments[0].last_trade_date, "2032-02-29");
});

test("CSV 봉을 미리보기 공통 자료형으로 바꾸고 잘못된 행을 오류로 보여준다", () => {
  const value = form();
  value.instruments[0].bars = "start,open,high,low,close,volume\n2031-06-02T09:00:00+09:00,100,100.25,99.75,100,0";
  const result = parseForm(value);
  assert.equal(result.errors.length, 0);
  assert.equal(result.input.instruments[0].bars[0].volume, 0);
  value.instruments[0].bars = value.instruments[0].bars.replace(",0", ",");
  assert.ok(parseForm(value).errors.some(error => error.field.endsWith(".bars")));
});
