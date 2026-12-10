import { useEffect, useRef, useState } from "react";
import type { ChangeEvent } from "react";
import { CASES, download, request } from "./api";
import type { FieldError, LabCase, MasterInstrument, Preview, RunInput, RunView } from "./api";
import { useRun } from "./useRun";

import {
  Icon,
  Badge,
  Notice,
  stateLabels,
  verdictLabel,
  tone,
  formatTime,
  stringify,
  IntentSummary,
  Metric,
  Empty,
  Ledger,
  Modal,
} from "./components";
import { DesignForm } from "./DesignForm";
import { SavedInputs } from "./SavedInputs";
import { formFromInput } from "./inputReuse";
import { parseBarsText } from "./barsInput";
import { instrumentForAccounts } from "./accountForm";
import { applyInstrumentSelection } from "./instrumentForm";
import { AssessmentPanel } from "./AssessmentPanel";
import { PlanProgress } from "./PlanProgress";
import { initialForm, instrumentKey, newInstrument, newIntent, parseForm } from "./form";
import type { Form, InstrumentForm } from "./form";
export default function App() {
  const [cases, setCases] = useState<LabCase[]>(CASES);
  const [capabilities, setCapabilities] = useState<string[]>([]);
  const [connected, setConnected] = useState(false);
  const [form, setForm] = useState<Form>(initialForm);
  const currentForm = useRef(form);
  currentForm.current = form;
  const inputLoadEpoch = useRef(0);
  const [screen, setScreen] = useState<"edit" | "review" | "run" | "history">(
    "edit",
  );
  const [preview, setPreview] = useState<Preview | null>(null);
  const [confirmedInput, setConfirmedInput] = useState<RunInput | null>(null);
  const [errors, setErrors] = useState<FieldError[]>([]);
  const [error, setError] = useState("");
  const [pollError, setPollError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState("");
  const { run, setRun, events } = useRun(
    screen === "run",
    setConnected,
    setPollError,
  );
  const [runs, setRuns] = useState<RunView[]>([]);
  const [eventFilter, setEventFilter] = useState("all");
  const [expandedEvent, setExpandedEvent] = useState<string | null>(null);
  const [helpOpen, setHelpOpen] = useState(false);
  const [finishOpen, setFinishOpen] = useState(false);
  const [downloadedFor, setDownloadedFor] = useState<string | null>(null);
  const selectedCase =
    cases.find((item) => item.id === form.case_id) || CASES[0];

  async function loadCatalog() {
    try {
      const [catalog, history] = await Promise.all([
        request<{ cases: LabCase[]; capabilities: string[] }>("/cases"),
        request<{ runs: RunView[] }>("/runs"),
      ]);
      if (catalog.cases?.length) setCases(catalog.cases);
      setCapabilities(catalog.capabilities || []);
      setRuns(history.runs || []);
      setConnected(true);
      setError("");
    } catch {
      setConnected(false);
    }
  }

  useEffect(() => {
    void loadCatalog();
  }, []);

  useEffect(() => {
    setExpandedEvent(null);
    setEventFilter("all");
  }, [run?.id]);
  function updateForm(patch: Partial<Form>) {
    inputLoadEpoch.current += 1;
    setForm((previous) => ({ ...previous, ...patch }));
    setErrors([]);
  }
  function updateInstrument(
    index: number,
    key: keyof InstrumentForm,
    value: string,
  ) {
    inputLoadEpoch.current += 1;
    setForm((previous) => {
      const instruments = previous.instruments.map((item, i) => {
        if (i !== index) return item;
        // 코드를 바꾸는 순간 이전 종목의 시험값을 비운다. 늦은 검색 응답이나
        // 동일 코드 판정으로 다른 종목의 가격·보유가 이어지지 않게 한다.
        if (key === "symbol" && item.symbol.trim() && item.symbol.trim() !== value.trim()) {
          return { ...newInstrument(), account_id: item.account_id, market: item.market,
            exchange: item.exchange, symbol: value };
        }
        return { ...item, [key]: value };
      });
      // 계좌와 종목을 함께 식별한다. 다른 계좌의 같은 종목 선택까지 바꾸지 않는다.
      // 사용자가 아직 선택하지 않은 빈 항목은 자동으로 연결하지 않는다.
      const old = previous.instruments[index];
      const intents = (key === "symbol" || key === "account_id") && old.symbol
        ? previous.intents.map(item => item.symbol === old.symbol.trim() && item.account_id === old.account_id.trim()
          ? {...item, ...(key === "symbol" ? {symbol: value.trim()} : {account_id: value.trim()})}
          : item)
        : previous.intents;
      return { ...previous, instruments, intents };
    });
    setErrors([]);
  }
  function applyInstrumentMaster(index: number, entry: MasterInstrument, expected: InstrumentForm) {
    inputLoadEpoch.current += 1;
    // 비동기 검색이 시작된 화면의 배열을 복사하지 않고 현재 편집값에서 원자적으로 갱신한다.
    setForm(previous => ({...previous, ...applyInstrumentSelection(previous, index, entry, expected)}));
    setErrors([]);
  }
  function chooseCase(item: LabCase) {
    inputLoadEpoch.current += 1;
    setForm((previous) => previous.case_id === item.id ? previous : ({
      ...previous,
      case_id: item.id,
      goal: item.id === "normal_hold" ? "hold_declared" : "restore_initial",
      target_intent_index: "0",
      reject_intent_index: "1",
      instruments:
        item.id === "second_leg_rejected_restore" &&
        previous.instruments.length === 1
          ? [...previous.instruments, instrumentForAccounts(previous.accounts)]
          : previous.instruments,
      intents:
        item.id === "second_leg_rejected_restore" &&
        previous.intents.length === 1
          ? [...previous.intents, newIntent()]
          : previous.intents,
    }));
    setErrors([]);
  }
  async function perform(label: string, action: () => Promise<void>) {
    setBusy(label);
    setError("");
    setMessage("");
    try {
      await action();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "요청 중 문제가 발생했습니다.",
      );
    } finally {
      setBusy("");
    }
  }
  async function previewRun() {
    const parsed = parseForm(form);
    setErrors(parsed.errors);
    if (!parsed.input) {
      document
        .getElementById("form-errors")
        ?.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    await perform("입력 검토 중", async () => {
      const result = await request<Preview>(
        "/runs/preview",
        "POST",
        parsed.input,
      );
      setPreview(result);
      setErrors(result.errors || []);
      if (result.valid) {
        setConfirmedInput(parsed.input!);
        setScreen("review");
        window.scrollTo({ top: 0, behavior: "smooth" });
      }
    });
  }
  async function createRun() {
    if (!confirmedInput) return;
    await perform("실험 생성 중", async () => {
      const created = await request<RunView>("/runs", "POST", confirmedInput);
      setRun(created);
      setScreen("run");
      setRuns((previous) => [
        created,
        ...previous.filter((item) => item.id !== created.id),
      ]);
      window.scrollTo({ top: 0, behavior: "smooth" });
    });
  }
  async function actionRun(action: "arm" | "finish" | "finalize") {
    if (!run) return;
    await perform(
      action === "arm"
        ? "실험 준비 중"
        : action === "finish"
          ? "정리 관찰 시작 중"
          : "실험 종료 중",
      async () => {
        const updated = await request<RunView>(
          `/runs/${encodeURIComponent(run.id)}/${action}`,
          "POST",
        );
        setRun(updated);
        setFinishOpen(false);
        setRuns((previous) => [
          updated,
          ...previous.filter((item) => item.id !== updated.id),
        ]);
        if (action === "finish")
          setMessage(
            "정리 동작을 관찰하고 있습니다. 대상 프로그램에서 필요한 정리를 마친 뒤 최종 종료해 주세요.",
          );
      },
    );
  }
  async function getFile(kind: "config" | "json" | "html") {
    if (!run) return;
    await perform("파일 다운로드 중", async () => {
      await download(
        `/runs/${encodeURIComponent(run.id)}/${kind === "config" ? "client-config" : `report?format=${kind}`}`,
        kind === "config" ? "test.config.json" : `lab-report-${run.id}.${kind}`,
      );
      if (kind === "config") {
        setDownloadedFor(run.id);
        setMessage(
          "연결 설정을 내려받았습니다. 대상 프로그램에 이 파일 경로를 전달해 직접 실행해 주세요.",
        );
      }
    });
  }
  function applySavedInput(value: unknown, source: string) {
    const loaded = formFromInput(value);
    if (!cases.some(item => item.id === loaded.case_id))
      throw new Error("이 입력의 시험 사례는 현재 서버에서 지원하지 않습니다.");
    // 입력만 복사한다. 이전 시험 ID·원장·인증·종료 상태는 새 시험에 넘기지 않는다.
    setForm(loaded);
    setPreview(null);
    setConfirmedInput(null);
    setRun(null);
    setDownloadedFor(null);
    setErrors([]);
    setPollError("");
    setScreen("edit");
    setMessage(`${source}의 입력을 불러왔습니다. 사례와 값을 수정·검토한 뒤 새 실험을 생성하세요. 기존 실험은 변경하지 않습니다.`);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
  async function loadPreviousInput(id: string) {
    const ticket = ++inputLoadEpoch.current;
    await perform("이전 입력 불러오는 중", async () => {
      const result = await request<{input: unknown}>(`/runs/${encodeURIComponent(id)}/input`);
      if (ticket !== inputLoadEpoch.current) return;
      applySavedInput(result.input, "이전 실험");
    });
  }
  async function importInput(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    const ticket = ++inputLoadEpoch.current;
    await perform("입력 파일 읽는 중", async () => {
      if (file.size > 2 * 1024 * 1024) throw new Error("입력 파일은 2MB 이내로 선택해 주세요.");
      let data: unknown;
      try { data = JSON.parse((await file.text()).replace(/^\uFEFF/, "")); }
      catch { throw new Error("유효한 UTF-8 JSON 입력 파일이나 Recovery Lab 보고서를 선택해 주세요."); }
      if (ticket === inputLoadEpoch.current) applySavedInput(data, file.name);
    });
  }
  function exportInput() {
    const parsed = parseForm(form);
    setErrors(parsed.errors);
    setError("");
    if (!parsed.input) {
      setError("현재 입력을 저장하려면 표시된 입력 오류를 먼저 수정해 주세요.");
      return;
    }
    // 접속 설정과 별도의 사용자 선언 파일이다. 서버 요청/시험 생성 없이 저장한다.
    const url = URL.createObjectURL(new Blob([JSON.stringify({schema_version: 1, input: parsed.input}, null, 2)], {type: "application/json"}));
    const link = document.createElement("a");
    link.href = url; link.download = "lab-input.json"; link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 0);
    setMessage("입력 파일을 저장했습니다. 다른 사례를 시험할 때 다시 불러와 수정할 수 있습니다.");
  }
  function startNew() {
    inputLoadEpoch.current += 1;
    setForm(initialForm());
    setPreview(null);
    setConfirmedInput(null);
    setErrors([]);
    setError("");
    setMessage("");
    setScreen("edit");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
  async function readBars(index: number, event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    const target = form.instruments[index];
    if (file.size > 2 * 1024 * 1024) {
      setError("봉 데이터 파일은 2MB 이내로 선택해 주세요.");
      return;
    }
    try {
      const bars = parseBarsText(await file.text());
      const current = currentForm.current.instruments[index];
      if (!current || current.symbol !== target?.symbol || current.account_id !== target?.account_id || current.market !== target?.market)
        throw new Error("파일을 읽는 동안 종목이 변경되었습니다. 해당 종목에서 파일을 다시 선택해 주세요.");
      updateInstrument(index, "bars", JSON.stringify(bars, null, 2));
      setError("");
      setMessage(`${file.name}: ${bars.length}개 봉을 읽었습니다. 준비용 차트 자료이며 자동 시세 재생은 하지 않습니다.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "파일을 읽지 못했습니다. JSON 또는 CSV 내용을 확인해 주세요.");
    }
    event.target.value = "";
  }
  const activeStep =
    screen === "edit"
      ? 0
      : screen === "review"
        ? 1
        : run?.state === "DRAFT" || run?.state === "ARMED"
          ? 2
          : 3;
  const finished = run?.state === "FINISHED" || run?.state === "ERROR";
  const visibleEvents = events.filter(
    (item) =>
      eventFilter === "all" ||
      (eventFilter === "fault"
        ? /fault|reject|cancel|error|fail|delay|lost/i.test(item.kind)
        : item.origin === eventFilter),
  );
  const origins = [...new Set(events.map((item) => item.origin))];

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <a
          className="brand"
          href="#"
          onClick={(event) => {
            event.preventDefault();
            if (screen !== "edit") setScreen(run ? "run" : "edit");
          }}
          aria-label="Recovery Lab 홈"
        >
          <span className="brand-icon">
            <Icon name="bridge" size={25} />
          </span>
          <span>
            Recovery<span className="brand-light"> Lab</span>
            <small>FUTURES PIONEERS</small>
          </span>
        </a>
        <div className="workspace-label">
          WORKSPACE <span>08</span>
        </div>
        <nav aria-label="주 메뉴">
          <button
            className={screen !== "history" ? "nav-item active" : "nav-item"}
            onClick={() => setScreen(run ? "run" : "edit")}
          >
            <Icon name="grid" />
            실험실
            <span className="nav-dot" />
          </button>
          <button
            className={screen === "history" ? "nav-item active" : "nav-item"}
            onClick={() => {
              inputLoadEpoch.current += 1;
              setScreen("history");
              void loadCatalog();
            }}
          >
            <Icon name="history" />
            실험 기록<span className="nav-count">{runs.length}</span>
          </button>
        </nav>
        <button className="sidebar-new" onClick={startNew}>
          <Icon name="plus" size={17} />새 실험 만들기
        </button>
        <div className="sidebar-note">
          <span className="note-mark">
            <Icon name="shield" size={21} />
          </span>
          <h3>
            실패를 재현하고,
            <br />
            복구를 확인하세요.
          </h3>
          <p>
            실제 주문 전에 로컬 환경에서
            <br />
            연결과 상태 일관성을 검증합니다.
          </p>
          <span className="local-tag">LOCAL SIMULATION</span>
        </div>
        <div className="sidebar-bottom">
          <button onClick={() => setHelpOpen(true)}>
            <Icon name="info" size={17} />
            연결 · 사용 안내
            <Icon name="chevron" size={15} />
          </button>
          <div className="connection-status">
            <span className={`status-dot ${connected ? "online" : ""}`} />
            <span>
              {connected ? "로컬 서버 연결됨" : "로컬 서버 연결 대기"}
            </span>
            <button
              title="서버 연결 다시 확인"
              aria-label="서버 연결 다시 확인"
              onClick={() => void loadCatalog()}
            >
              <Icon name="refresh" size={13} />
            </button>
          </div>
          <div className="sidebar-version">
            WEEK 08 <span>Recovery verification</span>
          </div>
        </div>
      </aside>
      <div className="main-shell">
        <header className="topbar">
          <div className="breadcrumb">
            워크스페이스
            <Icon name="chevron" size={13} />
            <strong>
              {screen === "history" ? "실험 기록" : "복구 검증 실험실"}
            </strong>
          </div>
          <div className="environment">
            <span className="status-dot online" />
            로컬 환경
            <span className="topbar-divider" />
            고정 시세
          </div>
        </header>
        <main>
          <div className="page-heading">
            <div>
              <div className="eyebrow">BUILD CONFIDENCE BEFORE EXECUTION</div>
              <h1>
                {screen === "history"
                  ? "실험 기록"
                  : screen === "run"
                    ? "연결부터 복구까지, 한눈에"
                    : "복구 검증 실험실"}
              </h1>
              <p>
                {screen === "history"
                  ? "실험별 관찰 결과와 판정 근거를 다시 확인하세요."
                  : "주문 연결에 장애를 더하고, 내 프로그램의 대응을 관찰하세요."}
              </p>
            </div>
            <div className="week-stamp">
              <span>WEEK</span>
              <strong>08</strong>
            </div>
          </div>
          {screen !== "history" && (
            <div className="steps" aria-label="실험 진행 단계">
              {["실험 설계", "입력 검토", "연결 준비", "관찰 · 결과"].map(
                (label, index) => (
                  <div
                    key={label}
                    className={`step ${index === activeStep ? "current" : index < activeStep ? "complete" : ""}`}
                  >
                    <span className="step-index">
                      {index < activeStep ? (
                        <Icon name="check" size={13} />
                      ) : (
                        `0${index + 1}`
                      )}
                    </span>
                    <span>{label}</span>
                    {index < 3 && <span className="step-line" />}
                  </div>
                ),
              )}
            </div>
          )}
          {(error || (screen === "run" && pollError)) && (
            <div className="global-error" role="alert">
              <Icon name="warning" size={18} />
              <span>{error || pollError}</span>
              <button
                aria-label="오류 메시지 닫기"
                onClick={() => {
                  setError("");
                  setPollError("");
                }}
              >
                <Icon name="close" size={17} />
              </button>
            </div>
          )}
          {message && (
            <div className="global-message" role="status">
              <Icon name="check" size={18} />
              <span>{message}</span>
              <button
                aria-label="안내 메시지 닫기"
                onClick={() => setMessage("")}
              >
                <Icon name="close" size={17} />
              </button>
            </div>
          )}
          {screen === "edit" && (
            <>
            <SavedInputs runs={runs} busy={busy} onLoad={loadPreviousInput} onImport={importInput} onExport={exportInput} />
            <DesignForm
              form={form}
              cases={cases}
              selectedCase={selectedCase}
              errors={errors}
              busy={busy}
              updateForm={updateForm}
              updateInstrument={updateInstrument}
              applyInstrumentMaster={applyInstrumentMaster}
              chooseCase={chooseCase}
              previewRun={previewRun}
              readBars={readBars}
              onHelp={() => setHelpOpen(true)}
            />
            </>
          )}

          {screen === "review" && confirmedInput && (
            <div className="review-layout">
              <section className="panel review-panel">
                <div className="review-banner">
                  <span className="success-icon">
                    <Icon name="check" size={25} />
                  </span>
                  <div>
                    <div className="eyebrow">READY FOR REVIEW</div>
                    <h2>실험 입력값을 확인해 주세요</h2>
                    <p>아래 값으로 실험을 만든 뒤 연결을 준비합니다.</p>
                  </div>
                  <Badge variant="green">서버 검증 완료</Badge>
                </div>
                <div className="panel-body">
                  <div className="review-meta">
                    <div>
                      <span>실험</span>
                      <strong>
                        {cases.find(
                          (item) => item.id === confirmedInput.case_id,
                        )?.title || confirmedInput.case_id}
                      </strong>
                    </div>
                    <div>
                      <span>이름</span>
                      <strong>
                        {confirmedInput.title || "서버가 자동 지정"}
                      </strong>
                    </div>
                    <div>
                      <span>목표</span>
                      <strong>
                        {confirmedInput.goal === "restore_initial"
                          ? "초기 포지션으로 복구"
                          : "선언한 주문 결과 보유"}
                      </strong>
                    </div>
                  </div>
                  <h3 className="subheading">고정 시세 · 초기 상태</h3>
                  <div className="table-scroll">
                    <table>
                      <thead>
                        <tr>
                          <th>계좌 · 시장</th>
                          <th>종목</th>
                          <th>호가 단위 / 승수</th>
                          <th>현재가</th>
                          <th>매수 / 매도 호가</th>
                          <th>주문 가능</th>
                          <th>초기 포지션</th>
                          <th>최종 거래일</th>
                        </tr>
                      </thead>
                      <tbody>
                        {confirmedInput.instruments.map((item) => (
                          <tr key={instrumentKey(item.account_id, item.symbol)}>
                            <td>{item.account_id || "default"}<small>{item.market === "overseas" ? "해외" : "국내"}{item.exchange ? ` · ${item.exchange}` : ""}</small></td>
                            <td>
                              <strong>{item.symbol}</strong>
                              <small>{item.name}</small>
                            </td>
                            <td>
                              {item.tick_size} / {item.multiplier}
                            </td>
                            <td>{item.last}</td>
                            <td>
                              {item.bid} / {item.ask}
                            </td>
                            <td>{item.orderable_quantity}</td>
                            <td className="emphasis">
                              {item.initial_position}
                            </td>
                            <td>{item.last_trade_date}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <div className="bar-summary">
                    봉 데이터:{" "}
                    {confirmedInput.instruments
                      .map(
                        (item) => `${instrumentKey(item.account_id, item.symbol)} ${item.bars?.length || 0}건`,
                      )
                      .join(" · ")}
                  </div>
                  <h3 className="subheading">
                    예상 주문 <span>판정 기준</span>
                  </h3>
                  <IntentSummary input={confirmedInput} />
                  <div className="review-timings">
                    <span>
                      관찰{" "}
                      <strong>{confirmedInput.observation_seconds}초</strong>
                    </span>
                    <span>
                      시험 발동 대기{" "}
                      <strong>
                        {confirmedInput.activation_timeout_seconds}초
                      </strong>
                    </span>
                    <span>
                      클라이언트 제한{" "}
                      <strong>{confirmedInput.client_timeout_seconds}초</strong>
                    </span>
                    <span>
                      응답 지연{" "}
                      <strong>{confirmedInput.response_delay_seconds}초</strong>
                    </span>
                  </div>
                  {(Object.keys(confirmedInput.fault_options || {}).length > 0 || confirmedInput.fill_schedule?.length) && (
                    <details className="server-details"><summary>적용할 장애 세부 조건 · 부분체결 일정</summary><pre>{stringify({fault_options: confirmedInput.fault_options, fill_schedule: confirmedInput.fill_schedule, reject_intent_index: confirmedInput.reject_intent_index})}</pre></details>
                  )}
                  <Notice>
                    이 주문 계획은 판정의 예상값입니다. 대상 프로그램으로 주문
                    지시를 전송하지 않습니다. 실행과 주문은 내 프로그램에서 직접
                    진행하세요.
                  </Notice>
                  {Boolean(preview?.summary) && (
                    <details className="server-details">
                      <summary>서버 검토 내용</summary>
                      <pre>{stringify(preview?.summary)}</pre>
                    </details>
                  )}
                  {Boolean(preview?.resolved) && (
                    <details className="server-details">
                      <summary>서버가 확정한 입력값</summary>
                      <pre>{stringify(preview?.resolved)}</pre>
                    </details>
                  )}
                </div>
              </section>
              <div className="form-actions">
                <button
                  className="button secondary"
                  onClick={() => setScreen("edit")}
                >
                  입력 수정
                </button>
                <button
                  className="button primary"
                  disabled={!!busy}
                  onClick={() => void createRun()}
                >
                  {busy || "확인하고 실험 만들기"}
                  <Icon name="arrow" size={17} />
                </button>
              </div>
            </div>
          )}

          {screen === "run" && run && (
            <>
              <section className="run-heading panel">
                <div>
                  <div className="run-title-line">
                    <h2>
                      {run.spec?.title ||
                        cases.find((item) => item.id === run.spec?.case_id)
                          ?.title ||
                        "복구 검증 실험"}
                    </h2>
                    <Badge variant={tone(run.state)}>
                      {stateLabels[run.state] || run.state}
                    </Badge>
                  </div>
                  <p className="run-id">
                    RUN {run.id}
                    <span>생성 {formatTime(run.created_at)}</span>
                  </p>
                </div>
                <div className="run-heading-actions">
                  {!finished &&
                    run.state !== "DRAFT" &&
                    run.state !== "FINISHING" && (
                      <button
                        className="button secondary danger-outline"
                        disabled={!!busy}
                        onClick={() => setFinishOpen(true)}
                      >
                        실험 마무리
                      </button>
                    )}
                  {run.state === "FINISHING" && (
                    <button
                      className="button primary"
                      disabled={!!busy}
                      onClick={() => setFinishOpen(true)}
                    >
                      최종 종료
                    </button>
                  )}
                  {finished && (
                    <button className="button secondary" onClick={startNew}>
                      <Icon name="plus" size={16} />새 실험
                    </button>
                  )}
                </div>
              </section>
              {run.state === "DRAFT" && (
                <section className="setup-banner">
                  <div className="setup-illustration">
                    <Icon name="link" size={35} />
                  </div>
                  <div>
                    <span className="eyebrow">CONNECTION SETUP</span>
                    <h2>준비가 되면 연결을 열어 주세요</h2>
                    <p>
                      실험을 준비하면 시험 발동 대기가 시작됩니다.
                      <br />
                      연결 설정을 받아 내 프로그램을 직접 실행하세요.
                    </p>
                  </div>
                  <button
                    className="button primary"
                    disabled={!!busy}
                    onClick={() => void actionRun("arm")}
                  >
                    {busy || "실험 준비하기"}
                    <Icon name="arrow" size={17} />
                  </button>
                </section>
              )}
              {!finished && run.state !== "DRAFT" && (
                <section className="panel connection-panel">
                  <div className="connection-panel-header">
                    <span className="mini-icon">
                      <Icon name="link" size={20} />
                    </span>
                    <div>
                      <h3>내 프로그램 연결하기</h3>
                      <p>
                        대상 프로그램의 실행과 주문은 사용자가 직접 진행합니다.
                      </p>
                    </div>
                    <Badge
                      variant={downloadedFor === run.id ? "green" : "neutral"}
                    >
                      {downloadedFor === run.id
                        ? "설정 다운로드 완료"
                        : "연결 설정 필요"}
                    </Badge>
                  </div>
                  <div className="manual-steps">
                    <div>
                      <span className="manual-number">1</span>
                      <div>
                        <strong>로컬 연결 설정 받기</strong>
                        <p>실제 NH 키 대신 실험 전용 접속 정보를 사용합니다.</p>
                        <button
                          className="button secondary small"
                          disabled={!!busy}
                          onClick={() => void getFile("config")}
                        >
                          <Icon name="download" size={15} />
                          연결 설정 JSON
                        </button>
                      </div>
                    </div>
                    <div>
                      <span className="manual-number">2</span>
                      <div>
                        <strong>내 프로그램 직접 실행</strong>
                        <p>기존 프로그램에 내려받은 설정 경로를 전달하세요.</p>
                        <code className="command">
                          내 프로그램 --config ./test.config.json
                        </code>
                      </div>
                    </div>
                    <div>
                      <span className="manual-number">3</span>
                      <div>
                        <strong>기존 직접 주문 기능 사용</strong>
                        <p>
                          예상 주문에 맞춰 주문한 뒤, 아래 원장과 이벤트를
                          확인하세요.
                        </p>
                        <span className="manual-footnote">
                          이 화면은 대상 프로그램의 실행 상태를 제어하지
                          않습니다.
                        </span>
                      </div>
                    </div>
                  </div>
                </section>
              )}
              <div className="metrics-grid">
                <Metric
                  icon="activity"
                  label="서버 관찰 상태"
                  value={stateLabels[run.state] || run.state}
                  detail="대상 프로그램의 실행 상태와 별개"
                />
                <Metric
                  icon="clock"
                  label={
                    run.state === "ARMED"
                      ? "시험 발동 대기 중"
                      : "관찰 잔여 시간"
                  }
                  value={
                    run.remaining_seconds === null ||
                    run.remaining_seconds === undefined
                      ? "—"
                      : `${Math.max(0, Math.ceil(run.remaining_seconds))}초`
                  }
                  detail={`첫 요청 ${formatTime(run.first_seen_at)}`}
                />
                <Metric
                  icon="warning"
                  label="장애 주입"
                  value={run.fault?.triggered ? "발동됨" : "미발동"}
                  detail={
                    run.fault?.triggered
                      ? `${run.fault.kind || ""} · ${formatTime(run.fault.at)}`
                      : run.spec?.case_id.startsWith("normal")
                        ? "정상 흐름 실험"
                        : "대상 요청을 기다립니다"
                  }
                />
                <Metric
                  icon="file"
                  label="관찰한 이벤트"
                  value={String(run.events_count ?? events.length)}
                  detail={`마지막 요청 ${formatTime(run.last_seen_at)}`}
                />
              </div>
              <AssessmentPanel run={run} />
              <div className="monitor-grid">
                <section className="panel">
                  <div className="compact-heading">
                    <h3>판정 체크리스트</h3>
                    <Badge variant={tone(run.verdict)}>
                      {verdictLabel(run.verdict)}
                    </Badge>
                  </div>
                  <div className="checks-list">
                    {run.checks?.length ? (
                      run.checks.map((check) => (
                        <div className="check-row" key={check.id}>
                          <span className={`check-icon ${tone(check.verdict)}`}>
                            <Icon
                              name={
                                tone(check.verdict) === "green"
                                  ? "check"
                                  : tone(check.verdict) === "red"
                                    ? "close"
                                    : "clock"
                              }
                              size={17}
                            />
                          </span>
                          <div>
                            <div className="check-title">
                              <strong>{check.title || check.id}</strong>
                              <Badge variant={tone(check.verdict)}>
                                {verdictLabel(check.verdict)}
                              </Badge>
                            </div>
                            <p>
                              {check.message || "서버의 판정을 기다립니다."}
                            </p>
                            {check.id === "plan_exercised" && (
                              <PlanProgress run={run} check={check} events={events} />
                            )}
                            {check.evidence_ids?.length ? (
                              <div className="evidence-links">
                                {check.evidence_ids.map((id) => (
                                  <button
                                    key={id}
                                    onClick={() => {
                                      const evidence = events.find(
                                        (item) =>
                                          item.id === id ||
                                          String(item.seq) === id,
                                      );
                                      if (evidence) {
                                        setEventFilter("all");
                                        setExpandedEvent(evidence.id);
                                        window.setTimeout(
                                          () =>
                                            document
                                              .getElementById(
                                                `event-${evidence.seq}`,
                                              )
                                              ?.scrollIntoView({
                                                behavior: "smooth",
                                                block: "center",
                                              }),
                                          50,
                                        );
                                      }
                                    }}
                                    title={`판정에 사용한 근거 사건 ${id}. 성공한 체결 기록도 포함됩니다.`}
                                  >
                                    근거 사건 #{id.split(":").pop()}
                                    <Icon name="chevron" size={10} />
                                  </button>
                                ))}
                              </div>
                            ) : null}
                          </div>
                        </div>
                      ))
                    ) : (
                      <Empty
                        icon="shield"
                        title="아직 판정이 없습니다"
                        description="실험이 진행되면 서버의 확인 결과를 표시합니다."
                      />
                    )}
                  </div>
                </section>
                <section className="panel">
                  <div className="compact-heading">
                    <h3>예상 주문 · 최종 목표</h3>
                    <span className="subtle">판정 기준</span>
                  </div>
                  <div className="panel-body compact">
                    {run.spec && (
                      <>
                        <IntentSummary input={run.spec} />
                        <div className="goal-line">
                          <Icon name="shield" size={17} />
                          <span>
                            {run.spec.goal === "restore_initial"
                              ? "초기 포지션으로 복구"
                              : "선언한 주문 결과 보유"}
                          </span>
                        </div>
                        <p className="inline-help">
                          주문 계획은 대상 프로그램으로 전달되지 않습니다.
                        </p>
                      </>
                    )}
                  </div>
                </section>
              </div>
              <Ledger
                title="현재 주문 원장"
                icon="file"
                data={run.ledger?.orders}
                kind="orders"
              />
              <section className="panel events-panel">
                <div className="compact-heading">
                  <div className="events-title">
                    <h3>이벤트 타임라인</h3>
                    <span
                      className={`live-indicator ${finished ? "stopped" : ""}`}
                    >
                      <span />
                      {finished ? "기록 완료" : "1초마다 갱신"}
                    </span>
                  </div>
                  <select
                    className="event-filter"
                    aria-label="이벤트 필터"
                    value={eventFilter}
                    onChange={(event) => setEventFilter(event.target.value)}
                  >
                    <option value="all">전체 이벤트</option>
                    <option value="fault">장애 · 취소 관련</option>
                    {origins.map((origin) => (
                      <option value={origin} key={origin}>
                        {origin}
                      </option>
                    ))}
                  </select>
                </div>
                {visibleEvents.length ? (
                  <div className="event-list">
                    {visibleEvents.map((event) => (
                      <div
                        className={`event-item ${expandedEvent === event.id ? "expanded" : ""}`}
                        key={`${event.run_id}-${event.seq}`}
                        id={`event-${event.seq}`}
                      >
                        <button
                          className="event-summary"
                          onClick={() =>
                            setExpandedEvent(
                              expandedEvent === event.id ? null : event.id,
                            )
                          }
                          aria-expanded={expandedEvent === event.id}
                        >
                          <span className="event-seq">
                            #{String(event.seq).padStart(3, "0")}
                          </span>
                          <span className="event-time">
                            {formatTime(event.at)}
                            <small>
                              +{(event.elapsed_ms / 1000).toFixed(1)}s
                            </small>
                          </span>
                          <span
                            className={`event-dot ${/fault|reject|error|lost/i.test(event.kind) ? "amber" : ""}`}
                          />
                          <span className="event-kind">{event.kind}</span>
                          <span className="event-origin">{event.origin}</span>
                          <Icon name="chevron" size={15} />
                        </button>
                        {expandedEvent === event.id && (
                          <div className="event-data">
                            <div>
                              이벤트 ID <code>{event.id}</code>
                            </div>
                            <pre>{stringify(event.data)}</pre>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                ) : (
                  <Empty
                    icon="activity"
                    title={
                      events.length
                        ? "필터에 맞는 이벤트가 없습니다"
                        : "첫 이벤트를 기다리고 있습니다"
                    }
                    description={
                      events.length
                        ? "다른 필터를 선택해 보세요."
                        : "서버가 관찰한 요청과 상태 변화를 시간순으로 표시합니다."
                    }
                  />
                )}
              </section>
              {run.issues?.length > 0 && (
                <section className="panel issues-panel">
                  <div className="compact-heading">
                    <h3>실험 중 확인할 내용</h3>
                    <Badge variant="amber">{run.issues.length}건</Badge>
                  </div>
                  <div className="panel-body">
                    {run.issues.map((issue, i) => (
                      <pre key={i}>{stringify(issue)}</pre>
                    ))}
                  </div>
                </section>
              )}
              <section
                className={`report-panel ${run.report_ready ? "ready" : ""}`}
              >
                <span className="report-icon">
                  <Icon name="file" size={29} />
                </span>
                <div>
                  <div className="eyebrow">EXPERIMENT REPORT</div>
                  <h3>
                    {run.report_ready
                      ? "실험 보고서가 준비되었습니다"
                      : "관찰이 끝나면 보고서로 확인하세요"}
                  </h3>
                  <p>
                    입력값, 주문 원장, 이벤트와 판정 근거를 함께 저장합니다.
                  </p>
                </div>
                <div className="report-actions">
                  <button
                    className="button secondary"
                    disabled={!run.report_ready || !!busy}
                    onClick={() => void getFile("json")}
                  >
                    <Icon name="download" size={16} />
                    JSON
                  </button>
                  <button
                    className="button primary"
                    disabled={!run.report_ready || !!busy}
                    onClick={() => void getFile("html")}
                  >
                    <Icon name="download" size={16} />
                    HTML 보고서
                  </button>
                </div>
              </section>
            </>
          )}

          {screen === "history" && (
            <section className="panel history-panel">
              <div className="compact-heading">
                <div>
                  <h3>
                    모든 실험{" "}
                    <span className="history-count">{runs.length}</span>
                  </h3>
                </div>
                <button className="button primary small" onClick={startNew}>
                  <Icon name="plus" size={15} />새 실험 만들기
                </button>
              </div>
              {runs.length ? (
                <div className="table-scroll">
                  <table className="history-table">
                    <thead>
                      <tr>
                        <th>실험</th>
                        <th>상태</th>
                        <th>판정</th>
                        <th>생성 시각</th>
                        <th>이벤트</th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {runs.map((item) => (
                        <tr key={item.id}>
                          <td>
                            <strong>
                              {item.spec?.title ||
                                cases.find((c) => c.id === item.spec?.case_id)
                                  ?.title ||
                                "복구 검증 실험"}
                            </strong>
                            <small>{item.id}</small>
                          </td>
                          <td>
                            <Badge variant={tone(item.state)}>
                              {stateLabels[item.state] || item.state}
                            </Badge>
                          </td>
                          <td>
                            <Badge variant={tone(item.verdict)}>
                              {verdictLabel(item.verdict)}
                            </Badge>
                          </td>
                          <td>{formatTime(item.created_at)}</td>
                          <td>{item.events_count || 0}건</td>
                          <td>
                            <button className="text-button" disabled={!!busy}
                              onClick={() => void loadPreviousInput(item.id)}>입력 불러오기</button>
                            <button
                              className="text-button"
                              onClick={() => {
                                setRun(item);
                                setScreen("run");
                                setError("");
                                setMessage("");
                                window.scrollTo({ top: 0, behavior: "smooth" });
                              }}
                            >
                              열기
                              <Icon name="arrow" size={14} />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <Empty
                  icon="history"
                  title="아직 실험 기록이 없습니다"
                  description="첫 실험을 만들고 내 프로그램의 복구 흐름을 확인하세요."
                />
              )}
            </section>
          )}
          <footer className="page-footer">
            <span>
              Recovery Lab <span>·</span> Futures Pioneers / Week 08
            </span>
            <span>
              <Icon name="shield" size={13} />
              로컬 모의 환경
            </span>
          </footer>
        </main>
      </div>
      {helpOpen && (
        <Modal title="내 프로그램 연결 안내" onClose={() => setHelpOpen(false)}>
          <div className="help-content">
            <Notice>
              실험실은 로컬 모의 서버입니다. 실제 NH 인증키는 입력하지 않습니다.
            </Notice>
            <ol>
              <li>
                <strong>입력하고 검토하기</strong>
                <p>
                  내 프로그램에 맞는 종목, 고정 시세, 초기 포지션과 예상 주문을
                  입력합니다. 봉 조회가 필요하면 JSON 또는 CSV를 추가하세요. 이전 입력도 불러와 수정할 수 있습니다.
                </p>
              </li>
              <li>
                <strong>실험 준비 · 설정 받기</strong>
                <p>
                  실험을 준비한 뒤 연결 설정 JSON을 받습니다. 파일에는 해당
                  실험의 접속 주소와 로컬 인증 정보가 들어 있습니다.
                </p>
              </li>
              <li>
                <strong>직접 실행하고 주문하기</strong>
                <p>
                  기존 프로그램에 <code>--config ./test.config.json</code>을
                  전달해 실행하고, 기존 직접 주문 기능을 사용하세요. 대상
                  프로그램이 이 설정 형식을 읽을 수 있어야 합니다.
                </p>
              </li>
              <li>
                <strong>정리 관찰 · 최종 종료</strong>
                <p>
                  실험 마무리로 정리 동작을 관찰한 뒤 최종 종료하면 실험 연결
                  키가 폐기됩니다. 이 버튼은 대상 프로그램을 멈추지 않습니다.
                </p>
              </li>
            </ol>
            <h4>상태를 읽는 방법</h4>
            <p>
              ‘첫 요청 대기’와 ‘서버 관찰 중’은 서버 상태입니다. 첫 요청 및
              마지막 요청 시각을 연결 근거로 확인하세요. 대상 프로그램이 실제로
              실행 중인지 이 화면에서 단정하지 않습니다.
            </p>
            {capabilities.length > 0 && (
              <details className="server-details">
                <summary>서버 지원 기능</summary>
                <div className="capability-list">
                  {capabilities.map((item) => (
                    <Badge key={item}>{item}</Badge>
                  ))}
                </div>
              </details>
            )}
          </div>
          <button
            className="button primary modal-full"
            onClick={() => setHelpOpen(false)}
          >
            확인했습니다
          </button>
        </Modal>
      )}
      {finishOpen && run && (
        <Modal
          title={
            run.state === "FINISHING"
              ? "실험을 최종 종료할까요?"
              : "실험 정리 관찰을 시작할까요?"
          }
          onClose={() => setFinishOpen(false)}
        >
          <div className="finish-content">
            <span className="finish-icon">
              <Icon name="warning" size={28} />
            </span>
            <p>
              {run.state === "FINISHING"
                ? "최종 원장과 판정을 확정하고 이 실험의 연결 키를 폐기합니다. 대상 프로그램에서 필요한 정리를 마쳤는지 확인하세요."
                : "새 실험 동작을 마무리하고, 대상 프로그램의 취소·포지션 복구 등 정리 요청을 계속 관찰합니다."}
            </p>
            <Notice variant="amber">
              이 동작은 실험실의 관찰을 종료하기 위한 절차입니다. 대상
              프로그램은 자동으로 멈추지 않습니다.
            </Notice>
            <div className="modal-actions">
              <button
                className="button secondary"
                disabled={!!busy}
                onClick={() => setFinishOpen(false)}
              >
                돌아가기
              </button>
              <button
                className="button primary"
                disabled={!!busy}
                onClick={() =>
                  void actionRun(
                    run.state === "FINISHING" ? "finalize" : "finish",
                  )
                }
              >
                {busy ||
                  (run.state === "FINISHING"
                    ? "키 폐기 · 최종 종료"
                    : "정리 관찰 시작")}
              </button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}
