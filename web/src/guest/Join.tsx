import { useRef, useState } from "react";
import { ApiError, api, saveGuest, type GuestIdentity } from "../shared/api";
import { Garland } from "../shared/Garland";
import { Spinner } from "../shared/ui";

export function Join({ onJoined }: { onJoined: (g: GuestIdentity) => void }) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    if (!name.trim()) {
      setErr("Write your name first, so people know whose song it is.");
      input.current?.focus();
      return;
    }
    setBusy(true);
    setErr("");
    try {
      const g = await api<GuestIdentity>("/api/join", { body: { name: name.trim() }, timeout: 60000 }); // may be waking up
      saveGuest(g);
      onJoined(g);
    } catch (x) {
      setErr(x instanceof ApiError ? x.message : "Couldn't join. Try again.");
      setBusy(false);
    }
  };
  return (
    <main className="g-join">
      <Garland count={12} />
      <span className="g-bigdisc" aria-hidden />
      <form onSubmit={submit} className="g-join-card">
        <h1>Pick the music tonight</h1>
        <p>Add songs from your phone and vote on what plays next.</p>
        <label className="g-nametag">
          <span>Your name</span>
          <input
            ref={input}
            // oxlint-disable-next-line jsx-a11y/autocomplete-valid -- it is valid: https://html.spec.whatwg.org/#autofill
            autoComplete="given-name"
            maxLength={24}
            value={name}
            onChange={(e) => setName(e.target.value)}
            autoFocus
            aria-invalid={!!err}
            aria-describedby="join-note"
          />
        </label>
        <p id="join-note" className={err ? "g-err" : "g-hint"} role={err ? "alert" : undefined}>
          {err || "It shows next to the songs you add."}
        </p>
        <button className="btn" aria-busy={busy}>
          {busy ? (
            <>
              <Spinner /> Joining
            </>
          ) : (
            "Join the party"
          )}
        </button>
      </form>
    </main>
  );
}
