import { useEffect, useState } from "react";
import type { ChangeEvent } from "react";
import type { FieldError, LabCase, MasterInstrument } from "./api";
import type { AccountForm, Form, InstrumentForm } from "./form";
import { instrumentKey, newIntent } from "./form";
import { InstrumentCatalog } from "./InstrumentCatalog";
import { InstrumentIdentity } from "./InstrumentIdentity";
import { accountInUse, accountNameError, editAccount, instrumentForAccounts, selectInstrumentAccount } from "./accountForm";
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
  applyInstrumentMaster: (index: number, entry: MasterInstrument, expected: InstrumentForm) => void;
  chooseCase: (item: LabCase) => void;
  previewRun: () => Promise<void>;
  readBars: (
    index: number,
    event: ChangeEvent<HTMLInputElement>,
  ) => Promise<void>;
  onHelp: () => void;
}

function AccountEditorRow({account, index, inUse, canRemove, onRename, onMarket, onRemove}: {
  account: AccountForm; index: number; inUse: boolean; canRemove: boolean;
  onRename: (name: string) => string; onMarket: (market: "domestic" | "overseas") => void; onRemove: () => void;
}) {
  // 이름 편집 중의 빈칸·접두어를 계좌 식별자로 사용하지 않는다. blur/Enter 때만 확정한다.
  const [draft, setDraft] = useState(account.account_id), [error, setError] = useState("");
  useEffect(() => { setDraft(account.account_id); setError(""); }, [account.account_id]);
  const commit = () => {
    const message = onRename(draft);
    setError(message);
    setDraft(message ? account.account_id : draft.trim());
  };
  return <div className="account-editor-row">
    <Field label={`시험 계좌 ${index + 1} 이름`} required hint="입력 후 다른 칸을 선택하거나 Enter를 누르면 확정합니다.">
      <input maxLength={80} value={draft} autoComplete="off" placeholder="시험 계좌 이름 직접 입력" aria-invalid={!!error}
        onChange={event => { setDraft(event.target.value); setError(""); }} onBlur={commit}
        onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); event.currentTarget.blur(); } }} />
      {error && <span className="form-error" role="alert">{error}</span>}
    </Field>
    <Field label={`시험 계좌 ${index + 1} 시장`} required hint="시장 변경 시 연결된 종목 시험값과 예상 주문의 종목 선택을 비웁니다.">
      <select value={account.market} onChange={event => onMarket(event.target.value as "domestic" | "overseas")}>
        <option value="domestic">국내</option><option value="overseas">해외</option>
      </select>
    </Field>
    <button type="button" className="text-button danger" disabled={!canRemove || inUse}
      title={inUse ? "이 계좌에 연결된 종목을 다른 계좌로 옮긴 뒤 삭제하세요." : "시험 계좌 삭제"} onClick={onRemove}>
      <Icon name="trash" size={14} />삭제
    </button>
  </div>;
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
  applyInstrumentMaster,
  chooseCase,
  previewRun,
  readBars,
  onHelp,
}: Props) {
  const responseDelayUsed = ["accepted_response_lost", "ambiguous_order_candidates", "history_visibility_delayed",
    "request_lost_before_acceptance", "timestamp_boundary"].includes(form.case_id);
  const accounts = form.accounts;
  // 입력 목록의 이름은 사용자가 정한다. 동일 계좌를 매 종목마다 다시 타이핑하지 않는다.
  const registeredAccounts = accounts.filter(item => item.account_id.trim());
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
                maxLength={200}
              />
            </Field>
            <div className="account-editor">
              <h3>시험 계좌 목록</h3>
              <p className="inline-help">실제 계좌번호 대신 직접 정한 이름을 한 번 입력한 뒤, 각 종목에서 선택하세요. 하나의 계좌에서는 하나의 시장만 사용합니다.</p>
              {accounts.map((account, accountIndex) => <AccountEditorRow key={accountIndex} account={account} index={accountIndex}
                inUse={accountInUse(form, account.account_id)} canRemove={accounts.length > 1}
                onRename={name => {
                  const message = accountNameError(form, accountIndex, name);
                  if (!message) updateForm(editAccount(form, accountIndex, {account_id: name.trim()}));
                  return message;
                }}
                onMarket={market => updateForm(editAccount(form, accountIndex, {market}))}
                onRemove={() => updateForm({accounts: accounts.filter((_, i) => i !== accountIndex)})} />)}
              {accounts.length < 16 && <button className="text-button" type="button" onClick={() => updateForm({accounts: [...accounts, {account_id: "", market: "domestic"}]})}>
                <Icon name="plus" size={15} />시험 계좌 추가
              </button>}
              <p className="inline-help">서로 다른 계좌에는 별도의 가짜 인증정보가 발급됩니다. 여러 계좌로 시험하려면 대상 프로그램도 계좌별 연결을 지원해야 합니다. 단일 계좌 프로그램은 모든 종목에 같은 계좌를 선택하세요.</p>
            </div>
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
                            intent.symbol === item.symbol && intent.account_id === item.account_id
                              ? { ...intent, symbol: "", account_id: "" }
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
                <div className="field-grid three">
                  <Field label="사용할 시험 계좌" required hint="위에서 등록한 계좌를 선택합니다. 실제 계좌번호가 아닙니다.">
                    <select value={item.account_id} onChange={event => updateForm(selectInstrumentAccount(form, index, event.target.value))}>
                      <option value="">시험 계좌 선택</option>
                      {registeredAccounts.map((account, i) => <option key={i} value={account.account_id.trim()}>
                        {account.account_id.trim()} · {account.market === "domestic" ? "국내" : "해외"}
                      </option>)}
                    </select>
                  </Field>
                  <Field label="요청 시장" hint="선택한 시험 계좌의 시장을 사용합니다.">
                    <input readOnly value={item.account_id ? item.market === "domestic" ? "국내" : "해외" : "계좌 선택 필요"} />
                  </Field>
                  <Field label="거래소 코드" required={item.market === "overseas"} hint={item.market === "overseas" ? "NH 해외 조회용 거래소 코드 직접 입력" : "국내 요청에서는 사용하지 않음"}>
                    <input value={item.exchange} disabled={item.market === "domestic"} onChange={event => updateInstrument(index, "exchange", event.target.value)} placeholder={item.market === "overseas" ? "직접 입력" : "해당 없음"} />
                  </Field>
                </div>
                <InstrumentCatalog market={item.market} label={`종목 ${index + 1}`}
                  onApply={entry => applyInstrumentMaster(index, entry, item)} />
                <InstrumentIdentity item={item} label={`종목 ${index + 1}`} onChange={(key, value) => updateInstrument(index, key, value)}
                  onApply={entry => applyInstrumentMaster(index, entry, item)} />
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
                    hint="매수는 +, 매도는 - · 미보유도 0을 직접 입력. 복구 목표는 이 값입니다."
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
                </div>
                <details className="bars-details instrument-response-details">
                  <summary><span>현재가 응답의 추가 정보 <span className="optional">선택</span></span><Icon name="chevron" size={14} /></summary>
                  <div className="bars-body">
                    <p>최종 거래일은 현재가 조회에 반환할 자료입니다. 이 날짜로 주문을 거절하거나 시험의 통과·실패를 판단하지 않습니다. 미입력하면 빈 값으로 반환합니다.</p>
                  <Field label="최종 거래일" hint="대상 프로그램이 이 값을 요구할 때 확인한 날짜 또는 명시적인 시험값을 입력하세요.">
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
                </details>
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
                      내 프로그램이 과거 1분봉 조회를 사용할 때만 입력하세요. JSON 배열 또는 CSV를 붙여 넣거나 파일로 불러올 수 있습니다.
                      이 자료는 차트 응답용이며, 실시간 시세로 순서대로 재생하지 않습니다.
                    </p>
                    <label className="field">
                      <span className="sr-only">
                        종목 {index + 1} 봉 데이터 JSON 또는 CSV
                      </span>
                      <textarea
                        className="code-input"
                        rows={5}
                        value={item.bars}
                        onChange={(event) =>
                          updateInstrument(index, "bars", event.target.value)
                        }
                        placeholder={'JSON 배열 또는 CSV 붙여 넣기\nstart,open,high,low,close,volume'}
                      />
                    </label>
                    <div className="bars-footer">
                      <code>start(ISO), open, high, low, close, volume</code>
                      <label className="file-upload">
                        <Icon name="plus" size={14} />
                        JSON · CSV 파일 불러오기
                        <input
                          type="file"
                          accept="application/json,text/csv,.json,.csv"
                          onChange={(event) => void readBars(index, event)}
                        />
                      </label>
                    </div>
                    <p className="inline-help">미입력 시 과거 조회는 0건입니다. 직접 주문 시험은 가능하지만 봉이 필요한 전략은 주문을 내지 못할 수 있으며, 이 경우 시험은 미실행으로 남을 수 있습니다. CSV 시각은 ISO 형식(예: 2026-01-02T09:00:00+09:00)을 사용하세요.</p>
                  </div>
                </details>
              </div>
            ))}
            {form.instruments.length < 16 && (
              <button
                className="add-row"
                onClick={() =>
                  updateForm({
                    instruments: [...form.instruments, instrumentForAccounts(accounts)],
                  })
                }
              >
                <Icon name="plus" size={16} />
                종목 추가<span>최대 16개</span>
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
                    value={intent.symbol ? instrumentKey(intent.account_id, intent.symbol) : ""}
                    onChange={(event) =>
                      updateForm({
                        intents: form.intents.map((item, i) =>
                          i === index
                            ? (() => {
                                const selected = form.instruments.find(instrument => instrumentKey(instrument.account_id, instrument.symbol) === event.target.value);
                                return { ...item, symbol: selected?.symbol.trim() || "", account_id: selected?.account_id.trim() || "" };
                              })()
                            : item,
                        ),
                      })
                    }
                  >
                    <option value="">종목 선택</option>
                    {form.instruments
                      .filter((item) => item.symbol.trim() && item.account_id.trim())
                      .map((item, i) => (
                        <option key={i} value={instrumentKey(item.account_id, item.symbol)}>
                          [{item.account_id.trim()} · {item.market === "overseas" ? "해외" : "국내"}] {item.symbol.trim()}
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
                    form.intents.length <= (selectedCase.min_intents || 1)
                  }
                  onClick={() =>
                    updateForm({
                      intents: form.intents.filter((_, i) => i !== index),
                      target_intent_index: "0",
                      reject_intent_index: "1",
                    })
                  }
                >
                  <Icon name="close" size={17} />
                </button>
              </div>
            ))}
            {form.intents.length < 16 && (
              <button
                className="add-row"
                onClick={() =>
                  updateForm({ intents: [...form.intents, newIntent()] })
                }
              >
                <Icon name="plus" size={16} />
                예상 주문 추가<span>최대 16건</span>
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
                label={form.case_id === "second_leg_rejected_restore" ? "거절할 진입" : "장애·부분체결 대상 진입"}
                hint={
                  form.case_id === "second_leg_rejected_restore"
                    ? "앞선 진입이 체결된 뒤 이 진입을 거절합니다(두 번째 이후 선택)."
                    : "서버가 이 순서의 주문을 장애 대상으로 판정합니다."
                }
              >
                <select
                  value={
                    form.case_id === "second_leg_rejected_restore"
                      ? form.reject_intent_index
                      : form.target_intent_index
                  }
                  onChange={(event) =>
                    updateForm(form.case_id === "second_leg_rejected_restore"
                      ? { reject_intent_index: event.target.value }
                      : { target_intent_index: event.target.value })
                  }
                >
                  {form.intents.map((_, i) => (
                    <option value={String(i)} key={i} disabled={form.case_id === "second_leg_rejected_restore" && i === 0}>
                      {i + 1}번째 주문
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            <div className="field-grid two timing-basic">
              <Field label="관찰 시간" hint="정상은 첫 진입, 장애는 첫 장애 발생부터 센 뒤 이 시점의 상태를 판정합니다.">
                <div className="input-unit"><input type="number" min="1" max="300" step="1" value={form.observation_seconds}
                  onChange={event => updateForm({observation_seconds: event.target.value})} /><span>초</span></div>
              </Field>
              <Field label="시험 시작을 기다릴 한도" hint="실험 준비 후 첫 진입·장애 발동까지 기다립니다. 이 시간을 모두 기다리는 것은 아닙니다.">
                <div className="input-unit"><input type="number" min="0.1" step="1" value={form.activation_timeout_seconds}
                  onChange={event => updateForm({activation_timeout_seconds: event.target.value})} /><span>초</span></div>
              </Field>
            </div>
            <p className="inline-help timing-example">예: 준비 40초 뒤 첫 진입하고 관찰 시간이 30초이면, 준비 70초 뒤의 상태를 판정합니다. 시간이 끝나도 대상 프로그램을 자동 종료하거나 청산하지 않습니다.</p>
            {responseDelayUsed ? <details className="bars-details timing-details">
              <summary><span>응답 지연 시험 설정 · 프로그램 대기 {form.client_timeout_seconds || "미입력"}초 / 서버 지연 {form.response_delay_seconds || "미입력"}초</span><Icon name="chevron" size={14} /></summary>
              <div className="bars-body">
                <div className="field-grid two">
                  <Field label="내 프로그램의 응답 대기 한도" required hint="프로그램에 별도로 설정한 값을 선언합니다. 이 화면이 실행 옵션을 바꾸지는 않습니다.">
                    <div className="input-unit"><input type="number" min="0.001" step="any" value={form.client_timeout_seconds}
                      onChange={event => updateForm({client_timeout_seconds: event.target.value})} /><span>초</span></div>
                  </Field>
                  <Field label="선택 응답을 늦출 시간" required hint="응답 불명을 일으키려면 프로그램의 실제 대기 한도보다 길어야 합니다.">
                    <div className="input-unit"><input type="number" min="0.001" step="any" value={form.response_delay_seconds}
                      onChange={event => updateForm({response_delay_seconds: event.target.value})} /><span>초</span></div>
                  </Field>
                </div>
                <p className="inline-help">프로그램이 1초만 기다리고 서버가 5초 늦추면 프로그램은 응답을 못 받을 수 있습니다. 접수·체결 여부는 선택한 사례에 따라 다르며, 실제 접수 지연·주문내역 표시 지연과 구별합니다.</p>
              </div>
            </details> : <p className="inline-help">이 사례에는 응답 지연을 주입하지 않으므로 응답 대기·지연 설정을 표시하지 않습니다.</p>}
          </div>
        </section>
        <section className="panel">
          <SectionTitle number="05" title="사례 세부 조건 · 부분체결" description="원장 처리 시각, 조회 표시, 통보 전달을 서로 다른 시험 조건으로 설정합니다." />
          <div className="panel-body">
            {form.case_id === "ambiguous_order_candidates" && <div className="field-grid two">
              <Field label="추가 외부 후보 주문 수" hint="1이면 대상 주문 외에 비슷한 주문 1개를 주입합니다."><input type="number" min="1" max="20" step="1" value={form.candidate_count} onChange={event => updateForm({candidate_count: event.target.value})} /></Field>
              <Field label="후보 표시 시각 차이(초)" hint="원주문에 대한 표시 시각 차이. 외부 주문의 소유 출처는 응답에 힌트로 노출하지 않습니다."><input type="number" min="0" max="3600" step="0.1" value={form.candidate_offset_seconds} onChange={event => updateForm({candidate_offset_seconds: event.target.value})} /></Field>
            </div>}
            {form.case_id === "history_visibility_delayed" && <Field label="주문내역 표시 지연(초)" hint="실제 접수·체결은 먼저 반영하고 선택 주문을 주문내역에 늦게 노출합니다. 잔고와는 별도 경로입니다."><input type="number" min="0.1" step="0.1" value={form.history_delay_seconds} onChange={event => updateForm({history_delay_seconds: event.target.value})} /></Field>}
            {form.case_id === "acceptance_delayed" && <Field label="실제 접수 확정 지연(초)" hint="원장 접수 대기 중에는 취소가 거절될 수 있고, 이후 접수·체결이 발생합니다."><input type="number" min="0.1" step="0.1" value={form.acceptance_delay_seconds} onChange={event => updateForm({acceptance_delay_seconds: event.target.value})} /></Field>}
            {form.case_id === "request_lost_before_acceptance" && <Notice>선택 요청은 주문 원장에 반영되지 않고 응답이 실패합니다. 포지션 0은 ‘복구 완료’와 구분해 표시합니다.</Notice>}
            {form.case_id === "timestamp_boundary" && <div className="field-grid two">
              <Field label="표시 접수 시각 오프셋(초)" hint="표시 시각만 이동하며 실제 원장 순서·관찰 마감을 바꾸지 않습니다."><input type="number" min="-3600" max="3600" step="0.001" value={form.timestamp_offset_seconds} onChange={event => updateForm({timestamp_offset_seconds: event.target.value})} /></Field>
              <Field label="표시 시각 정밀도"><select value={form.timestamp_precision} onChange={event => updateForm({timestamp_precision: event.target.value as Form["timestamp_precision"]})}><option value="seconds">초 단위</option><option value="milliseconds">밀리초 단위 시험 변형</option></select></Field>
            </div>}
            {!form.case_id.startsWith("normal") && <p className="inline-help">응답 지연은 원장 접수와 별개입니다. 해당 사례가 사용하는 전달 경로에만 적용합니다.</p>}
            <details className="bars-details">
              <summary><span>부분체결 일정 <span className="optional">선택</span></span><Icon name="chevron" size={14} /></summary>
              <div className="bars-body">
                <p>선택 진입의 최초 주문에 적용합니다. after_seconds는 접수 확정 뒤 경과 초, quantity는 그 시점에 새로 체결할 수량입니다. 생략하면 기본 체결 처리를 사용합니다. 거절 사례의 부분체결 대상은 첫 번째 진입입니다.</p>
                <label className="field"><span>체결 일정 JSON 배열</span><textarea className="code-input" rows={5} value={form.fill_schedule} onChange={event => updateForm({fill_schedule: event.target.value})} placeholder='[{"after_seconds": 0, "quantity": 1}, {"after_seconds": 2, "quantity": 1}]' /></label>
                <p className="inline-help">예시는 입력 형식 안내입니다. 실제 주문 수량에 맞게 직접 작성해야 하며 고정 호가·체결 일정은 실제 유동성 재현이 아닙니다.</p>
              </div>
            </details>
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
            <strong>직접 입력 · 보관 정보 선택</strong>
          </div>
          <div className="guide-rule">
            <span>시세 공급</span>
            <strong>고정 시세</strong>
          </div>
          <div className="guide-rule">
            <span>예상 주문</span>
            <strong>
              {`${selectedCase.min_intents || 1}–${selectedCase.max_intents || 16}건`}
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
