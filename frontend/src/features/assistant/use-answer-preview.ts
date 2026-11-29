import { useCallback, useLayoutEffect, useMemo, useRef, useState } from "react";

import type { AssistantAnswerPreviewEvent } from "./contracts";

const PREVIEW_LIFETIME_MS = 60_000;
const MAX_PREVIEW_CHARACTERS = 8_000;
const RECENT_ATTEMPTS = 32;

export type AnswerPreviewDraft = Pick<AssistantAnswerPreviewEvent,
  "conversation_id" | "turn_id" | "orchestration_run_id" | "attempt_id"> & {
  blocks: { index: number; text: string }[];
};

type Visit = { conversationId: string | null };
type Buffer = {
  draft: Omit<AnswerPreviewDraft, "blocks">;
  blocks: Map<number, string>;
  nextOffset: number;
  characters: number;
  frame: number | null;
  expiration: ReturnType<typeof setTimeout>;
};
type PreviewSession = {
  visit: Visit;
  pending: Buffer | null;
  retired: Set<string>;
};

function rememberRetired(session: PreviewSession, attemptId: string) {
  session.retired.add(attemptId);
  if (session.retired.size > RECENT_ATTEMPTS) {
    const oldest = session.retired.values().next().value;
    if (oldest !== undefined) session.retired.delete(oldest);
  }
}

function retire(session: PreviewSession) {
  const buffer = session.pending;
  if (!buffer) return;
  clearTimeout(buffer.expiration);
  if (buffer.frame !== null) cancelAnimationFrame(buffer.frame);
  session.pending = null;
  rememberRetired(session, buffer.draft.attempt_id);
}

export function answerPreviewKey(value: Pick<AnswerPreviewDraft, "turn_id" | "orchestration_run_id">) {
  return `preview:${value.turn_id}:${value.orchestration_run_id}`;
}

export function useAnswerPreview(scope: string, conversationId: string | null) {
  const visit = useMemo(() => ({ scope, conversationId }), [scope, conversationId]);
  const sessionRef = useRef<PreviewSession | null>(null);
  const [visible, setVisible] = useState<{ visit: Visit; draft: AnswerPreviewDraft } | null>(null);

  useLayoutEffect(() => {
    const session: PreviewSession = { visit, pending: null, retired: new Set() };
    sessionRef.current = session;
    return () => {
      retire(session);
      sessionRef.current = null;
    };
  }, [visit]);

  const clear = useCallback((attemptId?: string) => {
    const session = sessionRef.current;
    if (!session || session.visit !== visit) return;
    if (attemptId && session.pending?.draft.attempt_id !== attemptId) return;
    retire(session);
    setVisible(null);
  }, [visit]);

  const ingest = useCallback((event: AssistantAnswerPreviewEvent) => {
    const session = sessionRef.current;
    if (!session || session.visit !== visit || event.conversation_id !== visit.conversationId
      || session.retired.has(event.attempt_id)) return;
    const { attempt_id, turn_id, orchestration_run_id, conversation_id } = event;
    if (event.kind === "abort") {
      rememberRetired(session, attempt_id);
      clear(attempt_id);
      return;
    }

    if (session.pending?.draft.attempt_id !== attempt_id) {
      if (event.offset !== 0) {
        rememberRetired(session, attempt_id);
        return;
      }
      retire(session);
      session.pending = {
        draft: { attempt_id, turn_id, orchestration_run_id, conversation_id },
        blocks: new Map(),
        nextOffset: 0,
        characters: 0,
        frame: null,
        expiration: setTimeout(() => clear(attempt_id), PREVIEW_LIFETIME_MS),
      };
    }

    const buffer = session.pending;
    if (event.offset < buffer.nextOffset) return;
    const characters = buffer.characters + [...event.text].length;
    if (event.offset !== buffer.nextOffset || characters > MAX_PREVIEW_CHARACTERS
      || turn_id !== buffer.draft.turn_id || orchestration_run_id !== buffer.draft.orchestration_run_id) {
      clear(attempt_id);
      return;
    }

    buffer.nextOffset++;
    buffer.characters = characters;
    buffer.blocks.set(event.block_index, (buffer.blocks.get(event.block_index) ?? "") + event.text);
    if (buffer.frame !== null) return;
    buffer.frame = requestAnimationFrame(() => {
      buffer.frame = null;
      if (sessionRef.current !== session || session.pending !== buffer) return;
      const blocks = Array.from(buffer.blocks, ([index, text]) => ({ index, text })).sort((a, b) => a.index - b.index);
      setVisible({ visit, draft: { ...buffer.draft, blocks } });
    });
  }, [clear, visit]);

  return { draft: visible?.visit === visit ? visible.draft : null, ingest, clear };
}
