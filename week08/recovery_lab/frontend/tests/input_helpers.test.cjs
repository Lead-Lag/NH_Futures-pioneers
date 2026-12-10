// 재사용 입력과 CSV가 실제 주문·인증 상태를 옮기거나 빈값을 0으로 오해하지 않는지 검사한다.
const assert = require("node:assert/strict");
const {test} = require("node:test");
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm"), ts = require("typescript");
const cache = new Map();
function load(name) {
  if (cache.has(name)) return cache.get(name).exports;
  const filename = path.join(__dirname, "../src", name + ".ts");
  const code = ts.transpileModule(fs.readFileSync(filename, "utf8"), {compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022}}).outputText;
  const module = {exports: {}}; cache.set(name, module);
  vm.runInThisContext("(function(require,module,exports){" + code + "\n})", {filename})(id => id.startsWith("./") ? load(id.slice(2)) : require(id), module, module.exports);
  return module.exports;
}
const {parseBarsText} = load("barsInput");
const {formFromInput} = load("inputReuse");
const {parseForm} = load("form");
const bar = overrides => ({start: "2032-02-29T09:00:00+09:00", open: 100, high: 101, low: 99, close: 100, volume: 0, ...overrides});
const source = () => ({case_id: "timestamp_boundary", title: "원래 시험", goal: "restore_initial",
  observation_seconds: 30, activation_timeout_seconds: 120, client_timeout_seconds: .35, response_delay_seconds: 1.2,
  target_intent_index: 0, fault_options: {timestamp_offset_seconds: -.4, timestamp_precision: "milliseconds"},
  fill_schedule: [{after_seconds: 0, quantity: 1}],
  instruments: [{account_id: "사용자 계좌", market: "domestic", exchange: "", symbol: "USER-A", name: "가상 선물",
    tick_size: 1, multiplier: 10, last: 100, bid: 99, ask: 101, orderable_quantity: 10, initial_position: -2, bars: [bar()]}],
  intents: [{account_id: "사용자 계좌", symbol: "USER-A", side: "SELL", quantity: 1}]});

test("이전 입력은 깊은 복사로 편집되고 원본·원장·인증정보는 옮겨지지 않는다", () => {
  const raw = source();
  const wrapped = {run: {id: "old-run", input: {...raw, access_token: "SECRET", paper: {app_key: "SECRET"}}, ledger: {position: 99}, state: "ARMED"}};
  const form = formFromInput(wrapped);
  assert.equal(form.instruments[0].initial_position, "-2");
  assert.equal(form.timestamp_precision, "milliseconds");
  assert.equal(form.timestamp_offset_seconds, "-0.4");
  assert.equal(form.accounts.length, 1);
  assert.equal(parseForm(form).errors.length, 0);
  form.instruments[0].name = "수정한 선물";
  form.accounts[0].account_id = "수정 계좌";
  assert.equal(raw.instruments[0].name, "가상 선물");
  assert.equal(raw.instruments[0].account_id, "사용자 계좌");
  for (const key of ["run", "id", "access_token", "paper", "ledger", "state"]) assert.equal(Object.hasOwn(form, key), false, key);
});

test("raw·input·user_input·보고서 run.input 포장만 명시적으로 읽는다", () => {
  for (const value of [source(), {input: source()}, {user_input: source()}, {run: {input: source()}}]) {
    assert.equal(formFromInput(value).title, "원래 시험");
  }
  assert.throws(() => formFromInput({random: {input: source()}}), /시험 입력/);
  assert.throws(() => formFromInput({environment: "paper", paper: {app_key: "secret"}}), /test.config.json/);
});

test("빠진 사실·방향·수량은 0이나 매수로 발명하지 않고 편집할 빈칸으로 남긴다", () => {
  const raw = source();
  delete raw.instruments[0].initial_position;
  delete raw.instruments[0].tick_size;
  delete raw.intents[0].quantity;
  delete raw.intents[0].side;
  const form = formFromInput(raw);
  assert.equal(form.instruments[0].initial_position, "");
  assert.equal(form.instruments[0].tick_size, "");
  assert.equal(form.intents[0].quantity, "");
  assert.equal(form.intents[0].side, "");
  assert.ok(parseForm(form).errors.length);
});

test("접수 전 유실·후보·조회 지연 등 사례의 선택 값을 정확히 보존한다", () => {
  const raw = source();
  raw.case_id = "ambiguous_order_candidates";
  raw.fault_options = {candidate_count: 3, candidate_offset_seconds: 2, history_delay_seconds: 9};
  const form = formFromInput(raw);
  assert.equal(form.candidate_count, "3");
  assert.equal(form.candidate_offset_seconds, "2");
  form.case_id = "history_visibility_delayed";
  assert.equal(parseForm(form).input.fault_options.history_delay_seconds, 9);
});

test("계좌 목록을 중복 제거하고 옛 단일계좌 식별자만 호환한다", () => {
  const raw = source();
  raw.instruments.push({...raw.instruments[0], symbol: "USER-B"});
  assert.equal(formFromInput(raw).accounts.length, 1);
  delete raw.instruments[0].account_id;
  delete raw.intents[0].account_id;
  const old = formFromInput(raw);
  assert.equal(old.instruments[0].account_id, "default");
  assert.equal(old.intents[0].account_id, "default");
  const mismatch = source();
  mismatch.instruments.push({...mismatch.instruments[0], market: "overseas", symbol: "USER-B"});
  assert.throws(() => formFromInput(mismatch), /국내·해외/);
});

test("숫자 필드에서 boolean·무한대·객체를 수량이나 시각으로 읽지 않는다", () => {
  for (const value of [true, Infinity, {}, "NaN"]) {
    const raw = source(); raw.instruments[0].orderable_quantity = value;
    assert.throws(() => formFromInput(raw), /유한한 숫자/);
  }
  const raw = source(); raw.fill_schedule[0].quantity = true;
  assert.throws(() => formFromInput(raw), /부분체결/);
});

test("JSON·CSV는 동일한 봉을 읽고 UTF-8 BOM·CRLF·따옴표·재배열 헤더를 지원한다", () => {
  const csv = '\uFEFFvolume,close,start,high,open,low\r\n"0","100","2032-02-29T09:00:00+09:00","101","100","99"\r\n';
  assert.deepEqual(parseBarsText(csv), parseBarsText(JSON.stringify([bar()])));
});

test("CSV 빈 숫자·중복 헤더·알 수 없는 열·깨진 인용부호를 거부한다", () => {
  for (const csv of [
    "start,open,high,low,close,volume\n2032-02-29T09:00:00+09:00,100,101,99,100,",
    "start,open,high,low,close,close\n2032-02-29T09:00:00+09:00,100,101,99,100,0",
    "start,open,high,low,close,volume,extra\n2032-02-29T09:00:00+09:00,100,101,99,100,0,x",
    'start,open,high,low,close,volume\n"2032-02-29T09:00:00+09:00,100,101,99,100,0',
    'start,open,high,low,close,volume\n"2032-02-29T09:00:00+09:00"oops,100,101,99,100,0',
  ]) assert.throws(() => parseBarsText(csv));
});

test("JSON 객체·문자 숫자·빈 숫자·비정상 OHLC·거래량을 거부한다", () => {
  assert.throws(() => parseBarsText(JSON.stringify(bar())), /배열/);
  for (const row of [bar({open: "100"}), bar({open: null}), bar({high: 98}), bar({volume: -.1}), bar({volume: 1.5}), bar({open: 0})]) {
    assert.throws(() => parseBarsText(JSON.stringify([row])));
  }
});

test("실제로 없는 날짜와 시각 및 동일 순간의 중복 봉을 거부한다", () => {
  for (const start of ["0000-02-29T09:00:00+09:00", "2031-02-29T09:00:00+09:00", "2032-02-30T09:00:00+09:00", "2032-02-29T24:00:00+09:00", "2032-02-29"]) {
    assert.throws(() => parseBarsText(JSON.stringify([bar({start})])), /ISO/);
  }
  assert.throws(() => parseBarsText(JSON.stringify([bar(), bar({start: "2032-02-29T00:00:00Z"})])), /중복/);
  assert.throws(() => parseBarsText(JSON.stringify([bar(), bar({start: "2032-02-29T09:00:00"})])), /중복/);
});
