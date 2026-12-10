// 계좌 목록 편집은 시험 선언만 갱신한다. 인증정보·실제 계좌를 조회하지 않는다.
import type { AccountForm, Form } from "./form";
import { newInstrument } from "./form";

export function accountInUse(form: Form, account: string): boolean {
  const key = account.trim();
  return !!key && form.instruments.some(item => item.account_id.trim() === key);
}

/** 중복 이름으로 계좌 원장이 합쳐지지 않게 이름 확정 전에 검사한다. */
export function accountNameError(form: Form, index: number, name: string): string {
  const key = name.trim();
  if (key.includes("::") || key.length > 80) return "계좌 이름은 ::를 제외한 80자 이내로 입력하세요.";
  if (key && form.accounts.some((item, i) => i !== index && item.account_id.trim() === key))
    return "다른 시험 계좌가 이미 사용하는 이름입니다. 서로 다른 이름을 입력하세요.";
  if (!key && form.accounts[index] && accountInUse(form, form.accounts[index].account_id))
    return "종목에 연결된 계좌 이름은 비울 수 없습니다. 새 이름을 입력하세요.";
  return "";
}

/** 이름 변경은 연결된 같은 계좌만 갱신한다. 시장 변경 시 종목 시험값을 옮기지 않는다. */
export function editAccount(form: Form, index: number, patch: Partial<AccountForm>): Partial<Form> {
  const old = form.accounts[index];
  if (!old) return {};
  const next = { ...old, ...patch };
  if (accountNameError(form, index, next.account_id)) return {};
  const oldId = old.account_id.trim(), nextId = next.account_id.trim();
  const marketChanged = old.market !== next.market;
  return {
    accounts: form.accounts.map((item, i) => i === index ? next : item),
    instruments: form.instruments.map(item => oldId && item.account_id.trim() === oldId
      ? marketChanged ? { ...newInstrument(), account_id: nextId, market: next.market }
        : { ...item, account_id: nextId }
      : item),
    intents: form.intents.map(item => oldId && item.account_id.trim() === oldId
      ? { ...item, account_id: marketChanged ? "" : nextId, ...(marketChanged ? { symbol: "" } : {}) }
      : item),
  };
}

/** 사용자에게 이미 이름을 받은 유일한 계좌가 있을 때에만 새 종목 행에 연결한다. */
export function instrumentForAccounts(accounts: AccountForm[]) {
  const registered = accounts.filter(item => item.account_id.trim());
  return registered.length === 1
    ? { ...newInstrument(), account_id: registered[0].account_id.trim(), market: registered[0].market }
    : newInstrument();
}

export function selectInstrumentAccount(form: Form, index: number, accountId: string): Partial<Form> {
  const old = form.instruments[index];
  const account = form.accounts.find(item => item.account_id.trim() === accountId);
  if (!old) return {};
  const marketChanged = !!account && old.market !== account.market;
  const selected = account
    ? marketChanged ? { ...newInstrument(), account_id: accountId, market: account.market }
      : { ...old, account_id: accountId, market: account.market }
    : { ...old, account_id: "" };
  return {
    instruments: form.instruments.map((item, i) => i === index ? selected : item),
    intents: form.intents.map(item => old.symbol.trim() && item.symbol === old.symbol.trim()
      && item.account_id === old.account_id.trim()
      ? { ...item, account_id: marketChanged ? "" : accountId, ...(marketChanged ? { symbol: "" } : {}) }
      : item),
  };
}
