# Premium pass

Working log for branch `premium-pass`. Re-read this after any context loss.

## What this is

- **Stack:** FastAPI + uvicorn (Python), one process, state in memory. React + Vite + TypeScript web app. A Python home agent on the party PC drives Pear Desktop (YouTube Music). Hosted on Render's free plan (no paid services allowed).
- **Devices:** guests' phones (`/`), a TV or PC at 1920x1080 seen from a couch (`/tv`), the host's phone (`/host`), and a Windows PC running the agent.
- **Core flows:** (1) scan, name, search or paste, add; (2) vote and watch the order change; (3) vote to skip; (4) TV shows song, video, lyrics, up next, QR; (5) host runs the room; (6) everything survives a dropped phone, agent, player or server.
- **Why it's worth using:** anyone can add to the music in seconds with no app or account, the room decides the order, and the music never stops.

## Baseline (commit 792ab07)

| Check | Result |
|---|---|
| Tests, one process per file | 96 passed, **1 teardown error** in `test_integration.py` (exit 1), 96 s |
| `npm run build` (includes `tsc`) | exit 0 |
| Lint | none existed |
| `npm audit` | exit 1: 1 critical (vite), 1 moderate (esbuild) |
| Screens | captured at 390, 768, 1440 and 1920x1080 |

## Issues

Severity: P0 loses the party's music or data; P1 breaks a core flow or security boundary; P2 a clear defect; P3 polish.

| ID | Sev | Where | Problem | Fix | Status |
|---|---|---|---|---|---|
| B01 | P0 | `main.py` ws_agent, `Guest.tsx` | After a server restart, phones rejoin before the agent does. The server then isn't "empty", so it never restores the backup, and the agent's backup is overwritten: the whole queue is lost | Merge the backup into a freshly started server; keep guest ids | fixed |
| B02 | P1 | `main.py` limits | Join, add, search and socket limits are per IP at one-person levels. A party shares one IP, so the 7th guest is refused and phones and the TV can't reconnect | Per-guest limits stay; per-IP limits sized for a full house | fixed |
| B03 | P1 | `conductor.on_track` | A twice-missed song looks up replacements inside the agent's receive loop, which then can't read the replies: up to a minute of deadlock | Run it as its own task; forget misses once a song plays | fixed |
| B04 | P1 | `hub.py` | One stalled phone holds up every push to everyone for up to 5 s | One outbox and writer per client; only the latest state is kept | fixed |
| B05 | P1 | `Host.tsx`, `live.ts` | An expired host login shows a spinner forever | Return to the PIN screen and say why | open |
| B06 | P2 | `main.py`, `conductor.py` | After a restart, the default filler playlist is mixed into the host's restored one, with duplicates | Tie matching to the playlist it was started for; skip duplicates | fixed |
| B07 | P2 | `main.py` add_many | Playlist picks are matched one at a time and can outlast the phone's 15 s timeout: "No connection" although songs were added | Match in parallel, longer client timeout | fixed |
| B08 | P2 | `lrclib.py` | Any "instrumental" record is accepted, even for another song | Same title and artist check as lyrics | fixed |
| B09 | P2 | `Guest.tsx` | With no server, the phone shows a spinner forever; a failed search leaves a blank page; a cleared search can be filled by a late reply | Real offline, error and empty states; cancel stale replies | open |
| B10 | P2 | `sw.js` | Caches error pages as the app shell; never drops old files | Cache good responses only; versioned cache | open |
| B11 | P2 | `main.py` ws_agent | A replaced agent's old socket clears the new one's hand-off when it closes | Only the current link may clear it | fixed |
| B12 | P2 | `Host.tsx` | Failed or empty host searches show nothing; timing buttons overflow at 390 px | Show state; fix layout | open |
| B13 | P2 | `main.py` rules | A non-number in the rules gives a 500 | 422 with a message | fixed |
| B14 | P2 | tests | Teardown races uvicorn's own socket close | Drain the agent first | fixed |
| B15 | P3 | `engine.take_next` | Works out recently played songs for the filler and never uses them | Skip filler songs a guest just had | fixed |
| B16 | P3 | several | Dead code, vote flicker, tasks without references, limiter never tidied | Clean up | open |
| S01 | P1 | docs, `config.py` | The live host PIN is printed in a public repo, and is also the built-in default | No built-in PIN or agent token outside local dev; remove from docs; warn on /host. **Owner must change the PIN** | open |
| S02 | P1 | `main.py` add | A phone can name any YouTube video for the TV to play (`video_hint`) | The server remembers its own hints; the client's is ignored | fixed |
| S03 | P1 | `main.py` | Guest id `host` is guessable once the host adds a song: anyone can act as the host's guest | Reserve it | fixed |
| S04 | P1 | `live.ts`, `/ws` | Host login token and guest ids are in socket URLs, which are written to the server log | Send them as the first message; redact logs | open |
| S05 | P1 | `client_ip` | The PIN limit trusts a header the caller controls | Use the address the proxy vouches for, plus a global cap on wrong PINs | fixed |
| S06 | P2 | `main.py` | No security headers, public API docs, no body size limit | CSP and friends, docs off in production, 64 KB limit | fixed |
| S07 | P2 | `Dockerfile` | Runs as root | Unprivileged user | fixed |
| S08 | P2 | agent | Would send its token over plain `http://` to a remote server | Refuse unless it's this PC | fixed |
| S09 | P2 | `resolver.py` | Song refs go into outgoing URLs unchecked | Validate id format | fixed |
| S10 | P1 | `web/` | vite and esbuild advisories (critical, dev server) | Upgrade | open |
| U01 | P2 | all web | Looks like a generic dark list app; nothing says jukebox | Title-strip identity on the existing palette | open |
| U02 | P2 | guest | At 768 and 1440 px the header stretches full width and the page is mostly empty | Real wide layout | open |
| U03 | P2 | guest, TV | Queue order jumps with no movement: votes have no visible effect | Animate reordering | open |
| U04 | P2 | all | Fonts come from Google at runtime (slow, breaks offline) | Bundle them | open |
| U05 | P2 | several | Browser `prompt()` and `confirm()`; emoji and unicode glyphs as icons | In-page controls, drawn icons | open |
| U06 | P2 | guest | Vote buttons 40 px, some links under 44 px | 44 px minimum | open |

## Features added (at most 3)

1. **Plays on through a long internet outage.** The agent used to know only the next song; it now holds the next dozen in order and reports what it played, so nothing repeats. Justified: "the music never stops" is the app's main promise, and home internet is its weakest link.

## Decisions

- The `insecure-defaults` plugin needs a workflow runner this session doesn't have, so its checklist is applied by hand.
- The simulation used to give each fake guest its own IP address, which hid B02. All of them now share one.
- `HOST_PIN` and `AGENT_TOKEN` have no built-in values any more. Unset means nobody can sign in, not everybody.
- A backup is merged into a restarted server if it is under 12 hours old; older ones are only used when the server is empty, as before.
- Accepted: `/tv` has no login, so anyone with the link can open it. It shows only what guests already see.
