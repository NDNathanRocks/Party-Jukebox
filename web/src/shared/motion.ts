// Motion helpers on the browser's own animation engine (Web Animations): transform and opacity only.
import { useLayoutEffect, useRef, type RefObject } from "react";

export const EASE_OUT = "cubic-bezier(0.22, 1, 0.36, 1)";
export const calm = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

/**
 * Rows glide to their new place when the order changes. Mark each with data-flip="<id>".
 * Interruptible: a row that is still moving carries on from where it is, never from where it was going.
 */
export function useFlip(list: RefObject<HTMLElement | null>, order: string, duration = 460) {
  const last = useRef(new Map<string, number>());
  const running = useRef(new Map<string, Animation>());
  const width = useRef(0);
  useLayoutEffect(() => {
    const box = list.current;
    const now = new Map<string, number>();
    if (box) {
      const resized = width.current !== box.offsetWidth; // turned the phone: rows moved, but not in the queue
      width.current = box.offsetWidth;
      for (const el of Array.from(box.querySelectorAll<HTMLElement>("[data-flip]"))) {
        const id = el.dataset.flip!;
        // Measured inside the list: what offsetTop counts from changes while an ancestor is animated.
        const top = el.offsetTop - (el.offsetParent === box ? 0 : box.offsetTop);
        now.set(id, top);
        const before = last.current.get(id);
        if (resized || calm() || !el.animate) continue;
        if (before === undefined) {
          // someone else's new song slips in from the side; nothing moves when the page first opens
          if (last.current.size)
            el.animate([{ transform: "translateX(28px)", opacity: 0 }, { transform: "none", opacity: 1 }], { duration: 380, easing: EASE_OUT });
          continue;
        }
        const going = running.current.get(id);
        const shift = going?.playState === "running" ? new DOMMatrixReadOnly(getComputedStyle(el).transform).m42 : 0;
        const from = before + shift - top;
        if (Math.abs(from) < 1) continue;
        going?.cancel();
        el.style.zIndex = from > 0 ? "2" : "1"; // the one moving up passes over the others
        el.dataset.moving = "";
        const a = el.animate([{ transform: `translateY(${from}px)` }, { transform: "none" }], { duration, easing: EASE_OUT });
        a.onfinish = () => {
          el.style.zIndex = "";
          delete el.dataset.moving;
          running.current.delete(id);
        };
        running.current.set(id, a);
      }
    }
    last.current = now;
  }, [list, order, duration]);
}

/** A number that gives a little kick when it changes. Not a CSS entrance: those also replay whenever React moves
 * the row it sits in. */
export function useKick(el: RefObject<HTMLElement | null>, value: number, from: Keyframe, duration = 240) {
  const was = useRef(value);
  useLayoutEffect(() => {
    if (was.current === value) return;
    was.current = value;
    if (!calm()) el.current?.animate?.([from, {}], { duration, easing: EASE_OUT });
  });
}

/** Everything under a banner glides down when it arrives, and back up when it goes. In one jump, a thumb on its way
 * to a vote would land on another song. */
export function useGlide(room: RefObject<HTMLElement | null>, loaded: boolean) {
  const was = useRef<number | null>(null);
  useLayoutEffect(() => {
    const box = room.current;
    if (!box || !loaded) return;
    const banners = box.querySelector<HTMLElement>(":scope > .g-banners");
    const h = banners?.offsetHeight ?? 0;
    const from = (was.current ?? h) - h;
    was.current = h;
    if (!from) return;
    if (window.scrollY > 0) {
      // scrolled: the browser keeps the list where it is, except Safari
      if (!CSS.supports("overflow-anchor", "auto")) window.scrollBy(0, -from);
      return;
    }
    if (calm()) return;
    // on a phone the tabs are fixed to the screen, so only the page above them moves
    const parts = window.innerWidth < 900 ? [box.querySelector("main")] : Array.from(box.children).filter((el) => el !== banners);
    for (const el of parts) el?.animate?.([{ transform: `translateY(${from}px)` }, { transform: "none" }], { duration: 340, easing: EASE_OUT });
  });
}

/** Two pictures of the same thing: `to` starts where `from` was and settles into its own place. */
export function flyFrom(to: HTMLElement, from: { x: number; y: number; w: number }, w: number, duration: number) {
  const r = to.getBoundingClientRect();
  to.style.transformOrigin = "0 0";
  return to.animate([{ transform: `translate(${from.x - r.left}px, ${from.y - r.top}px) scale(${from.w / w})` }, { transform: "none" }], {
    duration,
    easing: EASE_OUT,
  });
}
