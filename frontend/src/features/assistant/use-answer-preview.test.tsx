import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { useAnswerPreview } from "./use-answer-preview";

const scope = {
  conversation_id: "11111111-1111-4111-8111-111111111111",
  turn_id: "22222222-2222-4222-8222-222222222222",
  orchestration_run_id: "33333333-3333-4333-8333-333333333333",
  attempt_id: "44444444-4444-4444-8444-444444444444",
};
const append = { ...scope, offset: 0, kind: "append" as const, block_index: 0, text: "Hi" };

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("batches updates per frame, deduplicates offsets, and retracts a gapped attempt", () => {
  let frame: FrameRequestCallback;
  const schedule = vi.fn((next: FrameRequestCallback) => { frame = next; return 1; });
  vi.stubGlobal("requestAnimationFrame", schedule);
  vi.stubGlobal("cancelAnimationFrame", vi.fn());
  const { result } = renderHook(() => useAnswerPreview("visit-A", scope.conversation_id));
  act(() => {
    result.current.ingest(append);
    result.current.ingest({ ...append, offset: 1, text: " there" });
    result.current.ingest({ ...append, offset: 1, text: " there" });
  });
  expect(schedule).toHaveBeenCalledTimes(1);
  expect(result.current.draft).toBeNull();
  act(() => frame(0));
  expect(result.current.draft?.blocks).toEqual([{ index: 0, text: "Hi there" }]);

  act(() => {
    result.current.ingest({ ...append, offset: 3, text: "late" });
    result.current.ingest({ ...append, offset: 2, text: "too late" });
  });
  expect(result.current.draft).toBeNull();
});

it("clears on abort, expiry and scope switch without applying a stale frame", () => {
  vi.useFakeTimers();
  const { result, rerender } = renderHook(({ visit }) => useAnswerPreview(visit, scope.conversation_id), {
    initialProps: { visit: "visit-A" },
  });
  act(() => {
    result.current.ingest(append);
    vi.advanceTimersByTime(20);
  });
  expect(result.current.draft).not.toBeNull();

  act(() => result.current.ingest({ ...scope, offset: 1, kind: "abort" }));
  expect(result.current.draft).toBeNull();
  const other = { ...append, attempt_id: "55555555-5555-4555-8555-555555555555" };
  act(() => result.current.ingest(other));
  const staleIngest = result.current.ingest;
  rerender({ visit: "visit-B" });
  act(() => {
    staleIngest(append);
    vi.advanceTimersByTime(20);
  });
  expect(result.current.draft).toBeNull();
  act(() => {
    result.current.ingest(other);
    vi.advanceTimersByTime(20);
  });
  expect(result.current.draft).not.toBeNull();
  act(() => vi.advanceTimersByTime(60_000));
  expect(result.current.draft).toBeNull();
});

it.each(["abort", "gap"] as const)("does not resurrect an unseen attempt after a preceding %s", (condition) => {
  vi.useFakeTimers();
  const { result } = renderHook(() => useAnswerPreview("visit-A", scope.conversation_id));
  const latest = { ...append, attempt_id: "55555555-5555-4555-8555-555555555555", text: "New attempt" };
  act(() => {
    result.current.ingest(latest);
    vi.advanceTimersByTime(20);
  });
  act(() => {
    result.current.ingest(condition === "abort"
      ? { ...scope, offset: 1, kind: "abort" }
      : { ...append, offset: 1 });
    result.current.ingest(append);
    vi.advanceTimersByTime(20);
  });
  expect(result.current.draft?.blocks).toEqual([{ index: 0, text: "New attempt" }]);
});
