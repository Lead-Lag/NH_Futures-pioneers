import { useEffect, useRef, useState } from "react";
import type { Dispatch, SetStateAction } from "react";
import { request } from "./api";
import type { LabEvent, RunView } from "./api";

export function useRun(
  enabled: boolean,
  onConnected: Dispatch<SetStateAction<boolean>>,
  onError: Dispatch<SetStateAction<string>>,
) {
  const [run, setRun] = useState<RunView | null>(null);
  const [events, setEvents] = useState<LabEvent[]>([]);
  const cursorRef = useRef(0);
  const eventRunRef = useRef<string | null>(null);
  // 화면은 서버의 스냅샷과 연속 이벤트만 관찰합니다. 이전 실험의 지연된
  // 응답이 현재 실험에 섞이지 않게 하며, 종료 시에도 마지막 증거를 읽습니다.
  // 대상 프로그램에 실행·중지 명령을 전송하는 기능은 없습니다.
  useEffect(() => {
    if (!run?.id || !enabled) return;
    const runId = run.id;
    let cancelled = false;
    let timer: number | undefined;
    if (eventRunRef.current !== runId) {
      eventRunRef.current = runId;
      cursorRef.current = 0;
      setEvents([]);
    }
    async function poll() {
      try {
        const [snapshot, batch] = await Promise.all([
          request<RunView>(`/runs/${encodeURIComponent(runId)}`),
          request<{ events: LabEvent[]; last_seq: number }>(
            `/runs/${encodeURIComponent(runId)}/events?after_seq=${cursorRef.current}`,
          ),
        ]);
        if (cancelled) return;
        setRun(snapshot);
        onConnected(true);
        onError("");
        cursorRef.current = Math.max(cursorRef.current, batch.last_seq || 0);
        setEvents((previous) => {
          const seen = new Set(previous.map((item) => item.seq));
          return [
            ...previous,
            ...(batch.events || []).filter((item) => !seen.has(item.seq)),
          ].sort((a, b) => a.seq - b.seq);
        });
        if (snapshot.state !== "FINISHED" && snapshot.state !== "ERROR")
          timer = window.setTimeout(() => void poll(), 1000);
      } catch (cause) {
        if (cancelled) return;
        onConnected(false);
        onError(
          `관찰 정보를 갱신하지 못했습니다. ${cause instanceof Error ? cause.message : ""}`,
        );
        timer = window.setTimeout(() => void poll(), 2000);
      }
    }
    void poll();
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, [run?.id, enabled, onConnected, onError]);

  return { run, setRun, events };
}
