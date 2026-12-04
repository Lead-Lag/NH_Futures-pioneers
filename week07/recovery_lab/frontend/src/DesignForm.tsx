import type { ChangeEvent } from "react";
import type { FieldError, LabCase } from "./api";
import type { Form, InstrumentForm } from "./form";
import { newInstrument, newIntent } from "./form";
import {
  Icon,
  Field,
  SectionTitle,
  Notice,
  CaseSymbol,
  stringify,
} from "./components";

interface Props {
  form: Form;
  cases: LabCase[];
  selectedCase: LabCase;
  errors: FieldError[];
  busy: string;
  updateForm: (patch: Partial<Form>) => void;
  updateInstrument: (
    index: number,
    key: keyof InstrumentForm,
    value: string,
  ) => void;
  chooseCase: (item: LabCase) => void;
  previewRun: () => Promise<void>;
  readBars: (
    index: number,
    event: ChangeEvent<HTMLInputElement>,
  ) => Promise<void>;
  onHelp: () => void;
}

// 입력 화면은 사용자 입력만 관리합니다. 서버 전송과 검토 결과 처리는 App에서
// 맡아, 입력 편집이 실험 생성이나 주문 실행을 일으키지 않게 분리합니다.
export function DesignForm({
  form,
  cases,
  selectedCase,
  errors,
  busy,
  updateForm,
  updateInstrument,
  chooseCase,
  previewRun,
  readBars,
  onHelp,
}: Props) {
  const allowedGoals =
    selectedCase.allowed_goals ||
    (form.case_id === "normal_hold"
      ? ["hold_declared"]
      : ["normal_round_trip", "second_leg_rejected_restore"].includes(
            form.case_id,
          )
        ? ["restore_initial"]
        : ["restore_initial", "hold_declared"]);
  return (
    <div className="design-grid">
      <div className="design-main">
        <section className="panel">
          <SectionTitle
            number="01"
            title="어떤 상황을 검증할까요?"
            description="정상 흐름부터 장애 복구까지, 하나의 실험을 선택하세요."
          />
          <div className="case-grid">
            {cases.map((item, index) => (
              <button
                key={item.id}
                className={`case-card ${form.case_id === item.id ? "selected" : ""}`}
                onClick={() => chooseCase(item)}
                aria-pressed={form.case_id === item.id}
              >
                <span className="case-top">
                  <CaseSymbol id={item.id} />
                  <span className="case-order">
                    CASE {String(index + 1).padStart(2, "0")}
                  </span>
                  <span className="radio-dot" />
                </span>
                <strong>{item.title}</strong>
                <span className="case-description">{item.description}</span>
                <span className="case-bottom">
                  <span>
                    {item.id.startsWith("normal") ? "정상 흐름" : "장애 주입"}
                  </span>
                  <Icon name="arrow" size={15} />
                </span>
              </button>
            ))}
          </div>
        </section>
        <section className="panel">
          <SectionTitle
            number="02"
            title="실험에 사용할 값"
            description="내 프로그램이 사용할 종목과 고정 시세를 직접 입력하세요."
            action={<span className="subtle">* 필수 입력</span>}
          />
          <div className="panel-body">
            <Field
              label="실험 이름"
              required
              hint="기록에서 실험을 구분할 이름을 직접 입력하세요."
            >
              <input
                value={form.title}
                onChange={(event) => updateForm({ title: event.target.value })}
                placeholder="실험을 구분할 이름을 입력하세요"
                maxLength={120}
              />
            </Field>
            <div className="input-separator" />
            {form.instruments.map((item, index) => (
              <div className="instrument-block" key={index}>
                <div className="instrument-heading">
                  <div>
                    <span className="row-index">
                      {String(index + 1).padStart(2, "0")}
                    </span>
                    <h3>종목 정보</h3>
                  </div>
                  {form.instruments.length > 1 && (
                    <button
                      className="text-button danger"
                      onClick={() =>
                        updateForm({
                          instruments: form.instruments.filter(
                            (_, i) => i !== index,
                          ),
                          intents: form.intents.map((intent) =>
                            intent.symbol === item.symbol
                              ? { ...intent, symbol: "" }
                              : intent,
                          ),
                        })
                      }
                    >
                      <Icon name="trash" size={14} />
                      삭제
                    </button>
                  )}
                </div>
                <div className="field-grid two">
                  <Field label="종목 코드" required>
                    <input
                      value={item.symbol}
                      onChange={(event) =>
                        updateInstrument(index, "symbol", event.target.value)
                      }
                      placeholder="직접 입력"
                      autoComplete="off"
                    />
                  </Field>
                  <Field label="종목명" required>
                    <input
                      value={item.name}
                      onChange={(event) =>
                        updateInstrument(index, "name", event.target.value)
                      }
                      placeholder="직접 입력"
                      autoComplete="off"
                    />
                  </Field>
                </div>
                <div className="field-grid three">
                  {(
                    [
                      ["tick_size", "호가 단위"],
                      ["multiplier", "승수"],
                      ["last", "현재가"],
                      ["bid", "매수 호가 (bid)"],
                      ["ask", "매도 호가 (ask)"],
                      ["orderable_quantity", "주문 가능 수량"],
                    ] as const
                  ).map(([key, label]) => (
                    <Field label={label} key={key} required>
                      <input
                        type="number"
                        step={key === "orderable_quantity" ? "1" : "any"}
                        min={key === "orderable_quantity" ? "0" : undefined}
                        value={item[key]}
                        onChange={(event) =>
                          updateInstrument(index, key, event.target.value)
                        }
                        placeholder="직접 입력"
                      />
                    </Field>
                  ))}
                </div>
                <div className="field-grid two">
                  <Field
                    label="초기 포지션"
                    required
                    hint="이 실험은 초기 포지션 0 사용 · 미보유도 0을 직접 입력"
                  >
                    <input
                      type="number"
                      step="1"
                      value={item.initial_position}
                      onChange={(event) =>
                        updateInstrument(
                          index,
                          "initial_position",
                          event.target.value,
                        )
                      }
                      placeholder="초기 수량 직접 입력"
                    />
                  </Field>
                  <Field label="최종 거래일" required>
                    <input
                      type="date"
                      value={item.last_trade_date}
                      onChange={(event) =>
                        updateInstrument(
                          index,
                          "last_trade_date",
                          event.target.value,
                        )
                      }
                    />
                  </Field>
                </div>
                <details className="bars-details">
                  <summary>
                    <span>
                      <Icon name="file" size={15} />봉 데이터{" "}
                      <span className="optional">선택</span>
                    </span>
                    <Icon name="chevron" size={14} />
                  </summary>
                  <div className="bars-body">
                    <p>
                      내 프로그램이 봉 조회를 사용할 때만 입력하세요. 입력한
                      데이터만 제공하며, 봉을 자동 생성하지 않습니다.
                    </p>
                    <label className="field">
                      <span className="sr-only">
                        종목 {index + 1} 봉 데이터 JSON
                      </span>
                      <textarea
                        className="code-input"
                        rows={5}
                        value={item.bars}
                        onChange={(event) =>
                          updateInstrument(index, "bars", event.target.value)
                        }
                        placeholder="JSON 배열 붙여 넣기"
                      />
                    </label>
                    <div className="bars-footer">
                      <code>start(ISO), open, high, low, close, volume</code>
                      <label className="file-upload">
                        <Icon name="plus" size={14} />
                        JSON 파일 불러오기
                        <input
                          type="file"
                          accept="application/json,.json"
                          onChange={(event) => void readBars(index, event)}
                        />
                      </label>
                    </div>
                  </div>
                </details>
              </div>
            ))}
            {form.instruments.length < 2 && (
              <button
                className="add-row"
                onClick={() =>
                  updateForm({
                    instruments: [...form.instruments, newInstrument()],
                  })
                }
              >
                <Icon name="plus" size={16} />
                종목 추가<span>최대 2개</span>
              </button>
            )}
            <Notice>
              시세는 실험 동안 고정됩니다. 입력한 값과 내 프로그램의 종목 설정이
              같은지 확인해 주세요.
            </Notice>
          </div>
        </section>
        <section className="panel">
          <SectionTitle
            number="03"
            title="예상 주문 계획"
            description="프로그램이 보낼 주문의 예상값입니다. 실험실에서 주문을 실행하지 않습니다."
          />
          <div className="panel-body">
            <div className="intent-labels">
              <span>순서</span>
              <span>종목</span>
              <span>방향</span>
              <span>수량</span>
              <span />
            </div>
            {form.intents.map((intent, index) => (
              <div className="intent-row" key={index}>
                <span className="intent-index">{index + 1}</span>
                <label>
                  <span className="sr-only">예상 주문 {index + 1} 종목</span>
                  <select
                    value={intent.symbol}
                    onChange={(event) =>
                      updateForm({
                        intents: form.intents.map((item, i) =>
                          i === index
                            ? { ...item, symbol: event.target.value }
                            : item,
                        ),
                      })
                    }
                  >
                    <option value="">종목 선택</option>
                    {form.instruments
                      .filter((item) => item.symbol.trim())
                      .map((item, i) => (
                        <option key={i} value={item.symbol.trim()}>
                          {item.symbol.trim()}
                          {item.name && ` · ${item.name}`}
                        </option>
                      ))}
                  </select>
                </label>
                <label>
                  <span className="sr-only">예상 주문 {index + 1} 방향</span>
                  <select
                    className={
                      intent.side === "BUY"
                        ? "buy-select"
                        : intent.side === "SELL"
                          ? "sell-select"
                          : ""
                    }
                    value={intent.side}
                    onChange={(event) =>
                      updateForm({
                        intents: form.intents.map((item, i) =>
                          i === index
                            ? {
                                ...item,
                                side: event.target.value as "" | "BUY" | "SELL",
                              }
                            : item,
                        ),
                      })
                    }
                  >
                    <option value="">방향 선택</option>
                    <option value="BUY">매수 BUY</option>
                    <option value="SELL">매도 SELL</option>
                  </select>
                </label>
                <label>
                  <span className="sr-only">예상 주문 {index + 1} 수량</span>
                  <input
                    type="number"
                    min="1"
                    step="1"
                    value={intent.quantity}
                    onChange={(event) =>
                      updateForm({
                        intents: form.intents.map((item, i) =>
                          i === index
                            ? { ...item, quantity: event.target.value }
                            : item,
                        ),
                      })
                    }
                    placeholder="직접 입력"
                  />
                </label>
                <button
                  className="icon-button remove-intent"
                  title="예상 주문 삭제"
                  aria-label={`예상 주문 ${index + 1} 삭제`}
                  disabled={
                    form.intents.length === 1 ||
                    form.case_id === "second_leg_rejected_restore"
                  }
                  onClick={() =>
                    updateForm({
                      intents: form.intents.filter((_, i) => i !== index),
                      target_intent_index: "0",
                    })
                  }
                >
                  <Icon name="close" size={17} />
                </button>
              </div>
            ))}
            {form.intents.length < 2 && (
              <button
                className="add-row"
                onClick={() =>
                  updateForm({ intents: [...form.intents, newIntent()] })
                }
              >
                <Icon name="plus" size={16} />
                예상 주문 추가<span>최대 2건</span>
              </button>
            )}
            <p className="inline-help">
              <Icon name="info" size={14} />
              복구를 위한 추가 주문은 원장과 이벤트에서 별도로 관찰합니다.
            </p>
          </div>
        </section>
        <section className="panel">
          <SectionTitle
            number="04"
            title="관찰 · 판정 기준"
            description="실험 시간과 도달해야 할 최종 상태를 정합니다."
          />
          <div className="panel-body">
            <div className="field-grid two">
              <Field label="최종 상태 목표">
                <select
                  value={form.goal}
                  onChange={(event) =>
                    updateForm({ goal: event.target.value as Form["goal"] })
                  }
                >
                  {allowedGoals.map((goal) => (
                    <option key={goal} value={goal}>
                      {goal === "restore_initial"
                        ? "초기 포지션으로 복구"
                        : "선언한 주문 결과 보유"}
                    </option>
                  ))}
                </select>
              </Field>
              <Field
                label="장애 대상 주문"
                hint={
                  form.case_id === "second_leg_rejected_restore"
                    ? "이 실험은 두 번째 주문을 거절합니다."
                    : "서버가 이 순서의 주문을 장애 대상으로 판정합니다."
                }
              >
                <select
                  value={
                    form.case_id === "second_leg_rejected_restore"
                      ? "1"
                      : form.target_intent_index
                  }
                  disabled={
                    form.case_id === "second_leg_rejected_restore" ||
                    form.case_id.startsWith("normal")
                  }
                  onChange={(event) =>
                    updateForm({ target_intent_index: event.target.value })
                  }
                >
                  {form.intents.map((_, i) => (
                    <option value={String(i)} key={i}>
                      {i + 1}번째 주문
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            <div className="timing-grid">
              {(
                [
                  [
                    "observation_seconds",
                    "관찰 시간",
                    "정상: 첫 진입 / 장애: 첫 장애 발생 기준",
                  ],
                  [
                    "activation_timeout_seconds",
                    "시험 발동 대기",
                    "준비 후 첫 진입·장애 발생을 기다리는 시간",
                  ],
                  [
                    "client_timeout_seconds",
                    "클라이언트 타임아웃",
                    "내 프로그램에 설정한 제한 시간",
                  ],
                  [
                    "response_delay_seconds",
                    "응답 지연",
                    "응답 유실 상황의 서버 지연",
                  ],
                ] as const
              ).map(([key, label, hint]) => (
                <Field key={key} label={label} hint={hint}>
                  <div className="input-unit">
                    <input
                      type="number"
                      min="0.1"
                      step={
                        key.includes("timeout") &&
                        key !== "activation_timeout_seconds"
                          ? "0.1"
                          : "1"
                      }
                      value={form[key]}
                      onChange={(event) =>
                        updateForm({ [key]: event.target.value })
                      }
                    />
                    <span>초</span>
                  </div>
                </Field>
              ))}
            </div>
          </div>
        </section>
        {errors.length > 0 && (
          <div className="validation-errors" id="form-errors" role="alert">
            <strong>
              <Icon name="warning" size={18} />
              입력값을 확인해 주세요
            </strong>
            <ul>
              {errors.map((item, index) => (
                <li key={index}>
                  {item.message}
                  <span>{item.field}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
        <div className="form-actions">
          <span>
            <Icon name="shield" size={16} />
            다음 단계에서 입력값을 검토합니다.
          </span>
          <button
            className="button primary"
            disabled={!!busy}
            onClick={() => void previewRun()}
          >
            {busy || "입력 검토하기"}
            <Icon name="arrow" size={17} />
          </button>
        </div>
      </div>
      <aside className="design-aside">
        <div className="guide-card">
          <div className="guide-kicker">SELECTED SCENARIO</div>
          <CaseSymbol id={selectedCase.id} />
          <h3>{selectedCase.title}</h3>
          <p>{selectedCase.description}</p>
          <div className="guide-rule">
            <span>입력 방식</span>
            <strong>직접 입력</strong>
          </div>
          <div className="guide-rule">
            <span>시세 공급</span>
            <strong>고정 시세</strong>
          </div>
          <div className="guide-rule">
            <span>예상 주문</span>
            <strong>
              {selectedCase.id === "second_leg_rejected_restore"
                ? "2건 필수"
                : `${selectedCase.min_intents || 1}–${selectedCase.max_intents || 2}건`}
            </strong>
          </div>
          {Boolean(selectedCase.notes) && (
            <details className="case-notes">
              <summary>실험 규칙 더 보기</summary>
              <pre>{stringify(selectedCase.notes)}</pre>
            </details>
          )}
          <div className="guide-divider" />
          <h4>실험은 이렇게 진행됩니다</h4>
          <ol className="guide-steps">
            <li>
              <span>1</span>
              <div>
                <strong>입력값 검토</strong>
                <p>종목과 예상 주문을 확인합니다.</p>
              </div>
            </li>
            <li>
              <span>2</span>
              <div>
                <strong>연결 파일 다운로드</strong>
                <p>준비 후 내 프로그램에 전달합니다.</p>
              </div>
            </li>
            <li>
              <span>3</span>
              <div>
                <strong>직접 실행 · 관찰</strong>
                <p>원장과 판정 근거를 확인합니다.</p>
              </div>
            </li>
          </ol>
        </div>
        <div className="scope-card">
          <Icon name="shield" size={20} />
          <h4>로컬에서 안전하게</h4>
          <p>
            연결 파일에는 이 실험의 접속 정보만 담깁니다. 실제 NH 인증키를
            입력할 필요가 없습니다.
          </p>
          <button onClick={() => onHelp()}>
            연결 방식 알아보기
            <Icon name="arrow" size={14} />
          </button>
        </div>
      </aside>
    </div>
  );
}
