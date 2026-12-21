import { useCallback, useLayoutEffect, useRef, useState } from "react";

const BOTTOM_THRESHOLD_PX = 64;

function bottom(viewport: HTMLElement) {
  return Math.max(0, viewport.scrollHeight - viewport.clientHeight);
}

export function useStickyTranscriptScroll(enabled = true) {
  const viewportRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const previousTop = useRef(0);
  const [showJump, setShowJump] = useState(false);

  const jumpToBottom = useCallback(() => {
    const viewport = viewportRef.current;
    if (!viewport) return;
    follow.current = true;
    viewport.scrollTop = bottom(viewport);
    previousTop.current = viewport.scrollTop;
    setShowJump(false);
  }, []);

  useLayoutEffect(() => {
    const viewport = viewportRef.current;
    const content = contentRef.current;
    if (!viewport || !content) return;
    if (!enabled) {
      viewport.scrollTop = 0;
      previousTop.current = 0;
      follow.current = true;
      return;
    }

    function syncScroll() {
      if (!viewport) return;
      const top = viewport.scrollTop;
      const remaining = bottom(viewport) - top;
      if (top < previousTop.current && remaining > 0) {
        follow.current = false;
      } else if (remaining <= 0 || (remaining <= BOTTOM_THRESHOLD_PX && top > previousTop.current)) {
        follow.current = true;
      } else if (remaining > BOTTOM_THRESHOLD_PX) {
        follow.current = false;
      }
      previousTop.current = top;
      setShowJump(!follow.current && remaining > 0);
    }

    function onResize() {
      if (!viewport) return;
      if (viewport.scrollTop < previousTop.current && bottom(viewport) > viewport.scrollTop) {
        syncScroll();
      }
      if (follow.current || bottom(viewport) <= viewport.scrollTop) jumpToBottom();
    }

    viewport.addEventListener("scroll", syncScroll, { passive: true });
    const observer = typeof ResizeObserver === "undefined" ? undefined : new ResizeObserver(onResize);
    observer?.observe(viewport);
    observer?.observe(content);
    onResize();

    return () => {
      observer?.disconnect();
      viewport.removeEventListener("scroll", syncScroll);
    };
  }, [enabled, jumpToBottom]);

  return { viewportRef, contentRef, showJump: enabled && showJump, jumpToBottom };
}
