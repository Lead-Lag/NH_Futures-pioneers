import { useEffect, useRef } from "react";
import type { ReactNode } from "react";
import type { RunInput, RunView } from "./api";

export type IconName =
  | "bridge"
  | "plus"
  | "grid"
  | "history"
  | "arrow"
  | "check"
  | "shield"
  | "download"
  | "link"
  | "clock"
  | "close"
  | "activity"
  | "file"
  | "info"
  | "chevron"
  | "trash"
  | "warning"
  | "refresh";
export function Icon({
  name,
  size = 20,
  className = "",
}: {
  name: IconName;
  size?: number;
  className?: string;
}) {
  const paths: Record<IconName, ReactNode> = {
    bridge: (
      <>
        <path d="M3 17V7h6v10M15 17V7h6v10M2 12h20M6 7V4m12 3V4" />
      </>
    ),
    plus: <path d="M12 5v14M5 12h14" />,
    grid: (
      <>
        <rect x="3" y="3" width="7" height="7" rx="1.5" />
        <rect x="14" y="3" width="7" height="7" rx="1.5" />
        <rect x="3" y="14" width="7" height="7" rx="1.5" />
        <rect x="14" y="14" width="7" height="7" rx="1.5" />
      </>
    ),
    history: (
      <>
        <path d="M3 11a9 9 0 1 1 2.8 7M3 4v7h7M12 7v5l3 2" />
      </>
    ),
    arrow: <path d="M4 12h16m-6-6 6 6-6 6" />,
    check: <path d="m5 12 4 4L19 6" />,
    shield: (
      <>
        <path d="m12 3 8 3v6c0 5-8 9-8 9s-8-4-8-9V6l8-3Z" />
        <path d="m8 12 3 3 5-6" />
      </>
    ),
    download: (
      <>
        <path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5" />
      </>
    ),
    link: (
      <>
        <path
          d="m10 13 4-4M8 16l-2 2a4 4 0 0 1-6-6l5-5a4 4 0 0 1 6 0m2 1 2-2a4 4 0 0 1 6 6l-5 5a4 4 0 0 1-6 0"
          transform="translate(1 0)"
        />
      </>
    ),
    clock: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 2" />
      </>
    ),
    close: <path d="m6 6 12 12M6 18 18 6" />,
    activity: <path d="M2 12h5l3-8 4 16 3-8h5" />,
    file: (
      <>
        <path d="M14 2H5v20h14V7l-5-5Zm0 0v6h5M8 13h8m-8 4h5" />
      </>
    ),
    info: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 11v6m0-10v.1" />
      </>
    ),
    chevron: <path d="m9 5 7 7-7 7" />,
    trash: (
      <>
        <path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7" />
      </>
    ),
    warning: (
      <>
        <path d="m12 3 10 18H2L12 3Z" />
        <path d="M12 9v5m0 3v.1" />
      </>
    ),
    refresh: (
      <>
        <path d="M20 7a9 9 0 1 0 1 9M21 3v5h-5" />
      </>
    ),
  };
  return (
    <svg
      className={className}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {paths[name]}
    </svg>
  );
}

export const stateLabels: Record<RunView["state"], string> = {
  DRAFT: "초안",
  ARMED: "첫 요청 대기",
  OBSERVING: "서버 관찰 중",
  FINISHING: "정리 관찰 중",
  FINISHED: "실험 종료",
  ERROR: "실험 오류",
};
export const verdictLabels: Record<string, string> = {
  PASS: "통과",
  FAIL: "실패",
  PENDING: "대기",
  WARN: "주의",
  WARNING: "주의",
  INCONCLUSIVE: "판정 보류",
  NOT_RUN: "미실행",
  SKIP: "해당 없음",
  SKIPPED: "해당 없음",
  UNKNOWN: "미확인",
  ERROR: "오류",
  UNSUPPORTED: "지원 범위 초과",
  NOT_EXERCISED: "미관찰",
};
export const verdictLabel = (value: string | undefined) =>
  value ? verdictLabels[value.toUpperCase()] || value : "대기";
export const tone = (value?: string): string => {
  if (["PASS", "PASSED", "FINISHED"].includes(value?.toUpperCase() || ""))
    return "green";
  if (["FAIL", "FAILED", "ERROR"].includes(value?.toUpperCase() || ""))
    return "red";
  if (
    [
      "WARN",
      "WARNING",
      "INCONCLUSIVE",
      "UNSUPPORTED",
      "NOT_EXERCISED",
    ].includes(value?.toUpperCase() || "")
  )
    return "amber";
  return "neutral";
};
export function formatTime(value?: string | null): string {
  if (!value) return "아직 없음";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString("ko-KR", {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false,
      });
}
export function stringify(value: unknown): string {
  return typeof value === "string"
    ? value
    : (JSON.stringify(value, null, 2) ?? "—");
}
export function display(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}
export function CaseSymbol({ id }: { id: string }) {
  return (
    <span className={`case-symbol ${id.startsWith("normal") ? "normal" : ""}`}>
      <Icon
        name={
          id.startsWith("normal")
            ? "check"
            : id === "cancel_fill_race"
              ? "activity"
              : "link"
        }
        size={20}
      />
    </span>
  );
}
export function Badge({
  children,
  variant = "neutral",
}: {
  children: ReactNode;
  variant?: string;
}) {
  return <span className={`badge ${variant}`}>{children}</span>;
}
export function Field({
  label,
  hint,
  children,
  required,
}: {
  label: string;
  hint?: string;
  children: ReactNode;
  required?: boolean;
}) {
  return (
    <label className="field">
      <span className="field-label">
        {label}
        {required && <span className="required">*</span>}
      </span>
      {children}
      {hint && <span className="field-hint">{hint}</span>}
    </label>
  );
}
export function SectionTitle({
  number,
  title,
  description,
  action,
}: {
  number: string;
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="section-heading">
      <div className="heading-copy">
        <span className="section-number">{number}</span>
        <div>
          <h2>{title}</h2>
          <p>{description}</p>
        </div>
      </div>
      {action}
    </div>
  );
}
export function Notice({
  children,
  variant = "blue",
}: {
  children: ReactNode;
  variant?: string;
}) {
  return (
    <div className={`notice ${variant}`}>
      <Icon
        name={variant === "amber" || variant === "red" ? "warning" : "info"}
        size={18}
      />
      <div>{children}</div>
    </div>
  );
}

export function IntentSummary({ input }: { input: RunInput }) {
  return (
    <div className="intent-summary">
      {input.intents?.map((item, index) => (
        <div key={index}>
          <span className="intent-index">{index + 1}</span>
          <strong>{item.account_id && <small className="intent-account">{item.account_id} · </small>}{item.symbol}</strong>
          <span className={item.side === "BUY" ? "buy-text" : "sell-text"}>
            {item.side === "BUY" ? "매수" : "매도"}
          </span>
          <span>{item.quantity}계약</span>
          {(input.case_id === "second_leg_rejected_restore"
            ? index === (input.reject_intent_index ?? 1)
            : index === input.target_intent_index) &&
            !input.case_id.startsWith("normal") && (
              <Badge variant="amber">장애 대상</Badge>
            )}
        </div>
      ))}
    </div>
  );
}
export function Metric({
  icon,
  label,
  value,
  detail,
}: {
  icon: IconName;
  label: string;
  value: string;
  detail: string;
}) {
  return (
    <div className="metric-card">
      <div className="metric-label">
        <span>{label}</span>
        <Icon name={icon} size={17} />
      </div>
      <strong>{value}</strong>
      <p>{detail}</p>
    </div>
  );
}
export function Empty({
  icon,
  title,
  description,
}: {
  icon: IconName;
  title: string;
  description: string;
}) {
  return (
    <div className="empty-state">
      <span>
        <Icon name={icon} size={25} />
      </span>
      <h4>{title}</h4>
      <p>{description}</p>
    </div>
  );
}

// 원장은 서버가 제공한 실제 상태만 표시합니다. 배열/종목별 사전 형태를 모두
// 읽을 수 있게 하며, 비어 있는 원장에 임의 포지션이나 가상 주문을 채우지 않습니다.
export function Ledger({
  title,
  icon,
  data,
  kind,
}: {
  title: string;
  icon: IconName;
  data: unknown;
  kind: "positions" | "orders";
}) {
  const rows: Record<string, unknown>[] = Array.isArray(data)
    ? data.map((value) =>
        value && typeof value === "object"
          ? (value as Record<string, unknown>)
          : { value },
      )
    : data && typeof data === "object"
      ? Object.entries(data).map(([key, value]) =>
          value && typeof value === "object"
            ? {
                [kind === "positions" ? "symbol" : "id"]: key,
                ...(value as Record<string, unknown>),
              }
            : { symbol: key, quantity: value },
        )
      : [];
  const preferred =
    kind === "positions"
      ? [
          "symbol",
          "initial_position",
          "quantity",
          "position",
          "net_quantity",
          "current_position",
        ]
      : [
          "account_id",
          "market",
          "order_id",
          "id",
          "symbol",
          "side",
          "quantity",
          "filled_quantity",
          "status",
        ];
  const allKeys = [...new Set(rows.flatMap((row) => Object.keys(row)))];
  const keys = [
    ...preferred.filter((key) => allKeys.includes(key)),
    ...allKeys.filter((key) => !preferred.includes(key)),
  ];
  const labels: Record<string, string> = {
    symbol: "계좌·종목",
    account_id: "시험 계좌",
    market: "시장",
    exchange: "거래소",
    instrument_key: "계좌·종목 키",
    cancelled: "취소 수량",
    owner: "시험 원장 출처",
    history_visible_at: "조회 노출 기준(내부)",
    initial_position: "초기",
    quantity: "수량",
    position: "포지션",
    net_quantity: "순수량",
    current_position: "현재",
    order_id: "주문 ID",
    id: "ID",
    side: "방향",
    filled_quantity: "체결 수량",
    status: "상태",
    value: "값",
    average_price: "평균가",
    price: "가격",
    filled: "체결",
    remaining_quantity: "잔량",
  };
  return (
    <section className="panel ledger-panel">
      <div className="compact-heading">
        <h3>
          <Icon name={icon} size={17} />
          {title}
        </h3>
        <span className="subtle">{rows.length}건</span>
      </div>
      {rows.length ? (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                {keys.map((key) => (
                  <th key={key}>{labels[key] || key}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => (
                <tr key={index}>
                  {keys.map((key) => (
                    <td key={key} title={display(row[key])}>
                      {display(row[key])}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <Empty
          icon={icon}
          title="아직 원장 데이터가 없습니다"
          description="서버가 관찰한 실제 상태만 표시합니다."
        />
      )}
    </section>
  );
}
export function Modal({
  title,
  children,
  onClose,
}: {
  title: string;
  children: ReactNode;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const bodyOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    dialogRef.current?.focus();
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeRef.current();
      if (event.key === "Tab") {
        const nodes = dialogRef.current?.querySelectorAll<HTMLElement>(
          'button:not(:disabled), a[href], input, select, textarea, [tabindex="0"]',
        );
        if (!nodes?.length) return;
        const first = nodes[0];
        const last = nodes[nodes.length - 1];
        if (
          event.shiftKey &&
          (document.activeElement === first ||
            document.activeElement === dialogRef.current)
        ) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => {
      document.body.style.overflow = bodyOverflow;
      window.removeEventListener("keydown", handleKey);
      previous?.focus();
    };
  }, []);
  return (
    <div
      className="modal-backdrop"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        tabIndex={-1}
        ref={dialogRef}
      >
        <div className="modal-heading">
          <h2>{title}</h2>
          <button
            className="icon-button"
            aria-label="창 닫기"
            onClick={onClose}
          >
            <Icon name="close" size={21} />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}
