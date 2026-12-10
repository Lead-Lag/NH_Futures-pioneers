import { useState } from "react";
import type { ChangeEvent } from "react";
import type { RunView } from "./api";
import { Icon, formatTime } from "./components";

interface Props {
  runs: RunView[];
  busy: string;
  onLoad: (id: string) => Promise<void>;
  onImport: (event: ChangeEvent<HTMLInputElement>) => Promise<void>;
  onExport: () => void;
}

/** 기록을 원본 시험에 덮어쓰지 않고 새 편집 화면으로 가져오는 입구다. */
export function SavedInputs({ runs, busy, onLoad, onImport, onExport }: Props) {
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState("");
  return <section className="panel saved-inputs">
    <div className="compact-heading">
      <div><h3>같은 엔진의 시험값, 다시 입력하지 마세요</h3>
        <p>이전 입력을 불러온 뒤 사례와 값을 수정해 새 실험을 만들 수 있습니다.</p></div>
      <button type="button" className="button secondary" aria-expanded={open}
        onClick={() => setOpen(value => !value)}><Icon name="history" size={16} />이전 입력 불러오기</button>
    </div>
    {open && <div className="panel-body reuse-body">
      <label className="field"><span>저장된 실험 선택</span>
        <select value={selected} disabled={!!busy} onChange={event => setSelected(event.target.value)}>
          <option value="">실험을 선택하세요</option>
          {runs.map(run => <option key={run.id} value={run.id}>
            {run.spec?.title || run.id} · {formatTime(run.created_at)}
          </option>)}
        </select>
      </label>
      <div className="reuse-actions">
        <button type="button" className="button primary small" disabled={!selected || !!busy}
          onClick={() => void onLoad(selected)}>선택한 입력 불러오기</button>
        <label className="file-upload"><Icon name="plus" size={14} />입력·보고서 JSON 불러오기
          <input type="file" accept="application/json,.json" disabled={!!busy} onChange={event => void onImport(event)} />
        </label>
        <button type="button" className="button secondary small" disabled={!!busy} onClick={onExport}>
          <Icon name="download" size={14} />현재 입력 JSON 저장</button>
      </div>
      <p className="inline-help">불러오면 현재 작성 중인 입력을 교체합니다. 이전 사례·시간 조건도 함께 채워지며 모든 값은 수정할 수 있습니다. 다른 장애는 불러온 후 선택하세요.</p>
      <p className="inline-help">시험 생성·연결·주문은 실행하지 않습니다. 이전 시험의 인증정보와 판정 결과는 가져오지 않으며, test.config.json은 입력 저장 파일이 아닙니다.</p>
    </div>}
  </section>;
}
