import { useCallback, useEffect, useState, useSyncExternalStore } from "react";

export function useMedia(query: string): boolean {
  const sub = useCallback(
    (cb: () => void) => {
      const m = window.matchMedia(query);
      m.addEventListener?.("change", cb);
      return () => m.removeEventListener?.("change", cb);
    },
    [query],
  );
  return useSyncExternalStore(sub, () => window.matchMedia(query).matches);
}

/** Re-renders every `ms`, for clocks and "plays in" times. */
export function useTick(ms: number) {
  const [, tick] = useState(0);
  useEffect(() => {
    const t = setInterval(() => tick((x) => x + 1), ms);
    return () => clearInterval(t);
  }, [ms]);
}
