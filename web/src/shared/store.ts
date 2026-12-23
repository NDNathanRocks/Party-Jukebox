// Browser storage that never throws: private windows and full disks refuse writes, and the app still has to work.
function wrap(kind: "localStorage" | "sessionStorage") {
  const memory = new Map<string, string>();
  return {
    get(k: string): string | null {
      try {
        return window[kind].getItem(k) ?? memory.get(k) ?? null;
      } catch {
        return memory.get(k) ?? null;
      }
    },
    set(k: string, v: string | null) {
      if (v === null) memory.delete(k);
      else memory.set(k, v);
      try {
        if (v === null) window[kind].removeItem(k);
        else window[kind].setItem(k, v);
      } catch {
        /* kept in memory for this visit */
      }
    },
  };
}
export const local = wrap("localStorage");
export const session = wrap("sessionStorage");
