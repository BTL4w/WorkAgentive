import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { useStickyTranscriptScroll } from "./use-sticky-transcript-scroll";

function TranscriptFixture({ enabled = true }: { enabled?: boolean }) {
  const { viewportRef, contentRef, showJump, jumpToBottom } = useStickyTranscriptScroll(enabled);
  return <>
    <div ref={viewportRef} data-testid="viewport"><div ref={contentRef} /></div>
    {showJump ? <button onClick={jumpToBottom}>Jump to latest message</button> : null}
  </>;
}

afterEach(() => vi.unstubAllGlobals());

it("follows growth within 64px, pauses on upward scroll, and resumes at the bottom", () => {
  let resize!: () => void;
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: () => void) { resize = callback; }
    observe() {}
    disconnect() {}
  });
  render(<TranscriptFixture />);
  const viewport = screen.getByTestId("viewport");
  let height = 464;
  Object.defineProperties(viewport, {
    clientHeight: { value: 100 },
    scrollHeight: { get: () => height },
  });
  viewport.scrollTop = 300;
  fireEvent.scroll(viewport);
  height = 500;
  act(resize);
  expect(viewport.scrollTop).toBe(400);
  fireEvent.scroll(viewport);

  viewport.scrollTop = 399;
  height = 510;
  act(resize); // A resize can be delivered before the queued user scroll event.
  fireEvent.scroll(viewport);
  expect(viewport.scrollTop).toBe(399);
  fireEvent.click(screen.getByRole("button", { name: "Jump to latest message" }));
  expect(viewport.scrollTop).toBe(410);

  fireEvent.scroll(viewport);
  viewport.scrollTop = 300;
  fireEvent.scroll(viewport);
  viewport.scrollTop = 400;
  fireEvent.scroll(viewport);
  height = 520;
  act(resize);
  expect(viewport.scrollTop).toBe(420);
});

it("starts the starter panel at the top and follows the first response", () => {
  const { rerender } = render(<TranscriptFixture />);
  const viewport = screen.getByTestId("viewport");
  Object.defineProperties(viewport, {
    clientHeight: { value: 300 },
    scrollHeight: { value: 810 },
  });
  viewport.scrollTop = 510;
  rerender(<TranscriptFixture enabled={false} />);
  expect(viewport.scrollTop).toBe(0);
  viewport.scrollTop = 100;
  fireEvent.scroll(viewport);
  expect(screen.queryByRole("button")).toBeNull();
  rerender(<TranscriptFixture />);
  expect(viewport.scrollTop).toBe(510);
});
