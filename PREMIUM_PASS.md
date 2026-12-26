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
| B05 | P1 | `Host.tsx`, `live.ts` | An expired host login shows a spinner forever | Return to the PIN screen and say why | fixed |
| B06 | P2 | `main.py`, `conductor.py` | After a restart, the default filler playlist is mixed into the host's restored one, with duplicates | Tie matching to the playlist it was started for; skip duplicates | fixed |
| B07 | P2 | `main.py` add_many | Playlist picks are matched one at a time and can outlast the phone's 15 s timeout: "No connection" although songs were added | Match in parallel, longer client timeout | fixed |
| B08 | P2 | `lrclib.py` | Any "instrumental" record is accepted, even for another song | Same title and artist check as lyrics | fixed |
| B09 | P2 | `Guest.tsx` | With no server, the phone shows a spinner forever; a failed search leaves a blank page; a cleared search can be filled by a late reply | Real offline, error and empty states; cancel stale replies | fixed |
| B10 | P2 | `sw.js` | Caches error pages as the app shell; never drops old files | Cache good responses only; versioned cache | fixed |
| B11 | P2 | `main.py` ws_agent | A replaced agent's old socket clears the new one's hand-off when it closes | Only the current link may clear it | fixed |
| B12 | P2 | `Host.tsx` | Failed or empty host searches show nothing; timing buttons overflow at 390 px | Show state; fix layout | fixed |
| B13 | P2 | `main.py` rules | A non-number in the rules gives a 500 | 422 with a message | fixed |
| B14 | P2 | tests | Teardown races uvicorn's own socket close | Drain the agent first | fixed |
| B15 | P3 | `engine.take_next` | Works out recently played songs for the filler and never uses them | Skip filler songs a guest just had | fixed |
| B16 | P3 | several | Dead code, vote flicker, tasks without references, limiter never tidied | Clean up | fixed |
| B17 | P1 | `main.py` snapshot loop | Found by the simulation: backups ran every 3 s, so a song confirmed as "Added" just before a restart was forgotten | Everything but votes is backed up within a quarter second | fixed |
| B18 | P1 | `Guest.tsx` rejoin | A phone back before the party PC rejoins, but its open socket is never told: "My songs" empties and it asks to join again every 3 s | Say who we are on the open socket | fixed |
| B19 | P1 | agent autopilot | In an internet outage, one song that can't play stops all the ones after it | Move on to the next; a hiccup gets three goes | fixed |
| B20 | P2 | agent | Songs that started while the line was dead but not yet noticed, or whose report got lost, play twice | Report every start since the server was last heard, until it answers | fixed |
| B21 | P2 | `engine.recover` | What the host changed between a restart and the party PC coming back was undone | Remember what the host touched, and keep it | fixed |
| B22 | P2 | `Add.tsx` | A link shared from another app is lost if the server is slow to answer | Keep it until it has been looked up | fixed |
| B23 | P2 | `conductor.player_cmd` | A Play that times out but works leaves the party marked as paused: nothing follows the song | Only a failed Pause is rolled back | fixed |
| B24 | P2 | `motion.ts` | The first reorder after opening the queue threw every row 175 px off | Measure rows inside the list | fixed |
| B25 | P2 | agent autopilot | A dead connection takes up to 50 s to notice; a song ending in that time was followed by YouTube's autoplay | With 5 s left and nothing handed over, the agent lines up the next song itself | fixed |
| B26 | P1 | `engine.ordered_queue` | Turns were forgotten as songs played: with Ana's five songs first, Ben's one waited until the end | Songs that just played count as turns | fixed |
| B27 | P2 | `textnorm.py` | Titles in other alphabets all came out empty: a Japanese song was refused as a copy of a Russian one | Keep every alphabet's letters | fixed |
| B28 | P2 | skip | A guest vote-skip restarted the music during the host's pause | Refused while paused | fixed |
| B29 | P2 | `conductor.py` | Play pressed on the party PC didn't end a pause made on the phone | It does now | fixed |
| B30 | P2 | `conductor.py` | After a restart while paused, Play did nothing if Pear had no song loaded | Pear says it's empty; the song that was on starts again. The pause itself is backed up too | fixed |
| B31 | P2 | `pear.py` | Pear restarted mid-song and came back paused: nobody was told, so silence | Reported, and the server presses play | fixed |
| B32 | P2 | `pear.py` | Tidying Pear's queue during a skip could start the wrong song | One queue change at a time | fixed |
| B33 | P2 | `engine.py`, `hub.py` | With 40 phones and 200 songs each push took 94 ms, and a long playlist froze the server for 0.4 s (on this PC) | Work the queue out once per change (11 ms, 5 ms) | fixed |
| B34 | P2 | `resolver.py` | On a small server ten guests searching at once waited up to 14 s for each other | Own thread pool; identical searches share one lookup | fixed |
| B35 | P3 | several | Two agents running kept throwing each other out; a slow host phone was signed out; a 100% skip threshold could never pass; a live stream never ends; a missing script was answered with the page; more than 20 picks failed; "Play next" refused a song already queued; player events waited on a dying connection; a slow reply could undo newer state; the TV tried YouTube only once | Each fixed, with a test where the server or agent was at fault | fixed |
| B36 | P2 | `engine.py`, `conductor.py` | A guest adding the playlist song that was already lined up made it repeat all night; skip, ban and restart didn't help. The same could happen after a restart, or with a playlist of one song | The lined-up song becomes theirs; the song that's on is never queued behind itself; a song starting over counts as a new turn | fixed |
| B37 | P2 | `resolver.py`, `textnorm.py` | With the party PC connected, search showed one version of each song and hid others ("Stay with Me" behind "Stay") | Versions are compared by full title and length; "with" is part of a title unless it's a credit | fixed |
| B38 | P3 | `engine.py` | A lined-up playlist song wasn't shown once a guest added something, so phones named the wrong next song | It's listed first | fixed |
| B39 | P3 | `main.py`, `agent.py` | A restarted agent didn't know the next songs until something changed; a song starting during its hello was lost | Told at once; nothing is sent past the hello | fixed |
| B40 | P3 | `conductor.py` | Pause pressed during a skip was undone | Paused again once the song has started | fixed |
| B41 | P3 | several | "undefined plays next" on the host page; fast taps on the timing buttons got lost; a Spotify playlist stopped filling after a restart; an empty search answer was kept for an hour | The title is sent; taps add up; it carries on; kept for 20 s | fixed |
| B42 | P2 | `Tv.tsx`, `conductor.py` | After a dropped connection the TV could stay on "Paused" (or run on) for the rest of the song: an old position message beat a newer state | The newer of the two decides, for position and play state alike; a reconnect sends the position at once | fixed |
| B43 | P2 | `engine.py` | With votes, the order shown wasn't always the order played (172 of 500 random parties) | One rule for every place: a song may follow another by the same person only with more votes than that one had. Tested on 300 random parties | fixed |
| B44 | P3 | `conductor.py`, `lrclib.py`, `resolver.py` | A failed lyrics or video lookup was remembered as "there is none"; a TV opened after a restart had no lyrics | Only real answers are kept; loaded again when missing | fixed |
| B45 | P3 | `conductor.py` | Skip votes that became enough because people left did nothing ("2 of 2"); a skip that failed while paused was never tried again | Checked every tick; the owed skip comes first | fixed |
| B46 | P3 | `conductor.py` | A song was lost if Pear or the party PC was away longer than the rest of it | The clock stops with the player; what was left is remembered | fixed |
| B47 | P3 | `engine.py`, `conductor.py` | A banned guest's song still played if it was next | Taken out, and another one is handed over | fixed |
| B48 | P3 | `engine.py` | A song that came back from the player was marked "moved up by the host", or lost its place | "Was next" is a mark of its own | fixed |
| B49 | P3 | `resolver.py` | With the party PC connected, a short result list was never filled with videos | It is, both ways | fixed |
| B50 | P3 | `Guest.tsx`, `Host.tsx` | Nobody told a guest that their song couldn't be played; an announcement they had closed stayed hidden when shown again | A message on their phone and the host's; the closed mark goes with the announcement | fixed |
| B51 | P3 | agent | A second agent on standby still trimmed Pear's queue | It leaves the queue alone | fixed |
| B52 | P3 | server | Dead code: `RefBody`, `handed_at`, two `Client` fields, the `stopped` message, the host action `auto` | Removed | fixed |
| B53 | P2 | `conductor.py` | A song the host started by hand in Pear was replaced after 2.5 s, against what the docs promise | One that comes on in the middle of ours, with no skip or command under way, is left to finish | fixed |
| B54 | P3 | `conductor.py` | Party playlist songs were lost for good if search was down while the playlist loaded | They stay on the list and are looked up again | fixed |
| B55 | P3 | `engine.py` | After an outage "Just played" was out of order; a song from an old backup counted as just played | Filed when it really ended, before the ones that followed | fixed |
| B56 | P3 | `agent_link.py` | A command under way when the agent reconnected waited out its 20 s | It ends with its connection | fixed |
| B57 | P3 | `VideoLayer.tsx` | After a long pause the TV could give up on a video that never had its chance | Pauses don't count | fixed |
| B58 | P3 | `hub.py` | With a full house every vote could cost Render's small CPU most of its time | Updates are spaced by what they cost, so at most a fifth goes to them | fixed |
| B59 | P3 | server | A tree badge that no page ever showed; a host seek action with no button | Removed, and from DECISIONS.md | fixed |
| B60 | P2 | `main.py`, `engine.py` | A backup days old was restored whole into an empty server, so songs from a trial evening could start the party | From a backup over 12 hours old only rules, bans and the party playlist are taken | fixed |
| B61 | P3 | `engine.py` | With few people adding, a guest could get a third song in five ahead of a better voted one | The votes exception applies there too | fixed |
| B62 | P3 | `resolver.py` | Spotify not answering gave a bare error 500 | Said in words | fixed |
| B63 | P3 | `conductor.py` | A song banned or taken out while it was being handed over still started | Checked again when the player answers | fixed |
| B64 | P3 | `main.py`, `Add.tsx` | Wrong or missing reasons for some playlist songs | Every song sent gets an answer, and all kinds are mentioned | fixed |
| B65 | P3 | `Guest.tsx` | "Your song is up next" could buzz again for the same song; any refusal while rejoining could cost a guest their name and songs | Told once; only a ban or a bad name sends them back | fixed |
| B66 | P3 | `Queue.tsx` | "Just played, 5 min ago" went by the phone's own clock | The server's clock | fixed |
| B67 | P3 | `engine.py` | A party playlist song without a listed length was never followed in time | The player's length is used | fixed |
| B68 | P3 | `pear.py` | A copy of the song in autoplay's own list could be taken for the one just added | Only the place right after the current song counts | fixed (checked with a stand-in Pear) |
| B69 | P3 | docs | DECISIONS.md and PROTOCOL.md were behind the code | Updated | fixed |
| B70 | P1 | `pear.py` | A guest's song that YouTube Music skips without a word blocked every guest song behind it, and Skip didn't help: the agent jumped back to an old copy and then reported "no response" | It picks the nearest copy, remembers what else came on, and takes the skipped copies out: two misses and the song is gone, in about 10 s | fixed |
| B71 | P2 | `main.py`, `NowPlaying.tsx` | With the music paused at the PC, votes to skip started it again | Skipping waits, and the button says "Paused" (at first it didn't: phones aren't sent the field it looked at. Seen in the real app, now a browser test) | fixed |
| B72 | P3 | `conductor.py` | Autoplay that started with nothing waiting kept a new song waiting until its end | It gives way whenever something of ours is added | fixed |
| B73 | P3 | `engine.py` | After a short drop the song that was on could be listed as just played | Only filed when a new one came after it | fixed |
| B74 | P3 | `pear.py` | A song handed twice to a slow Pear could play again later | The spare copy is taken out after every hand-off | fixed |
| B75 | P3 | `spotify.py` | With Spotify down, guests were told their link was wrong | "Spotify isn't answering" | fixed |
| B76 | P3 | `engine.py` | Votes down kept counting after they were switched off, and nobody could take them back | They're cleared | fixed |
| B77 | P3 | `Guest.tsx`, `resolver.py`, `agent.py`, docs | A ban could be dodged in the second after a restart; a search could show 5 results instead of 12; song/video pairs weren't sent again after a server restart; PROTOCOL.md | All four | fixed |
| B78 | P3 | `resolver.py` | A blocked song could be swapped for another one by the same artist with nearly the same name ("Pt. 1" for "Pt. 2") | Digits in the title must match and the title be nearly identical | fixed (part numbers in brackets, words or Roman numerals still slip through: accepted, very rare) |
| B79 | P3 | `conductor.py` | A live stream in the party playlist would never end | Left out | fixed |
| B80 | P3 | `main.py` | Skip while the PC was away ended the host's pause although nothing was skipped | The pause holds | fixed |
| B81 | P3 | `Tv.tsx`, `Host.tsx` | The TV said "Paused" when the music had run out; a volume drag the phone took over showed a volume never sent | Both | fixed |
| B82 | P2 | `host.css` | The host page on some phones jumped 24 px when the font arrived (layout shift 0.23, Lighthouse 89) | The guest count has its own line there from the start; a browser test holds the fonts back and measures every page | fixed |
| B83 | **P0** | `agent/players/pear.py` | With YouTube Music on Video, a song plays under its video's id. The agent started it again forever; skip and add never got through. Seen by the host on Dec 25. An earlier review had suspected a differing id twice and it was left as "try on the real player", which wasn't done | Both ids count as the song; positions in song time. 12 tests copy the real queue; 10 of the first 11 failed on the old code | fixed, not yet tried on the real player |
| B84 | P1 | `conductor.py` | A song that never came on was retried without end | Passed over after three goes | fixed |
| B85 | P2 | everywhere | Christmas look, wording and playlist after Christmas | Year-round look; "Tonight's theme" text; "Throwback Party" | fixed |
| S12 | P2 | `main.py` | Changing the host PIN signed nobody out for up to 3 days | The PIN is part of the login's signature | fixed |
| S11 | P2 | `main.py` login | Strangers guessing PINs could lock the host out | The party's own address is exempt from the shared cap (its own cap stays) | fixed |
| S01 | P1 | docs, `config.py` | The live host PIN is printed in a public repo, and is also the built-in default | No built-in PIN or agent token outside local dev; remove from docs; warn on /host. **Owner must change the PIN** | fixed |
| S02 | P1 | `main.py` add | A phone can name any YouTube video for the TV to play (`video_hint`) | The server remembers its own hints; the client's is ignored | fixed |
| S03 | P1 | `main.py` | Guest id `host` is guessable once the host adds a song: anyone can act as the host's guest | Reserve it | fixed |
| S04 | P1 | `live.ts`, `/ws` | Host login token and guest ids are in socket URLs, which are written to the server log | Send them as the first message; redact logs | fixed |
| S05 | P1 | `client_ip` | The PIN limit trusts a header the caller controls | Use the address the proxy vouches for, plus a global cap on wrong PINs | fixed |
| S06 | P2 | `main.py` | No security headers, public API docs, no body size limit | CSP and friends, docs off in production, 64 KB limit | fixed |
| S07 | P2 | `Dockerfile` | Runs as root | Unprivileged user | fixed |
| S08 | P2 | agent | Would send its token over plain `http://` to a remote server | Refuse unless it's this PC | fixed |
| S09 | P2 | `resolver.py` | Song refs go into outgoing URLs unchecked | Validate id format | fixed |
| S10 | P1 | `web/` | vite and esbuild advisories (critical, dev server) | Upgrade | fixed |
| U01 | P2 | all web | Looks like a generic dark list app; nothing says jukebox | Title-strip identity on the existing palette | fixed |
| U02 | P2 | guest | At 768 and 1440 px the header stretches full width and the page is mostly empty | Real wide layout | fixed |
| U03 | P2 | guest, TV | Queue order jumps with no movement: votes have no visible effect | Animate reordering | fixed |
| U04 | P2 | all | Fonts come from Google at runtime (slow, breaks offline) | Bundle them | fixed |
| U05 | P2 | several | Browser `prompt()` and `confirm()`; emoji and unicode glyphs as icons | In-page controls, drawn icons | fixed |
| U06 | P2 | guest | Vote buttons 40 px, some links under 44 px | 44 px minimum | fixed |
| U07 | P2 | TV | The song change ran at 24 fps on integrated graphics: a full-screen blur was recomputed on every frame of the cross-fade | Paint the blurred art once on a small canvas (112 fps or more) | fixed |
| U08 | P2 | TV | A long announcement covered the QR code, and slid in diagonally | Keep it over the lyrics; no transform clash | fixed |
| U09 | P3 | guest | The page jumped down 52 px when the first state arrived (CLS 0.048) | Loading shape matches the real header (CLS 0.001) | fixed |
| U10 | P3 | TV | Half the side was empty with no requests | The QR code grows and invites the next song | fixed |
| U11 | P2 | `Queue.tsx` | Your own new song faded out and in again each time it moved down the list | The entrance plays once | fixed |
| U12 | P2 | `Tv.tsx` | "X added" cards piled up over Up next | One card, and a burst shares it ("Jonas added 3 songs") | fixed |
| U13 | P2 | `Guest.tsx` | "No connection" stayed after the phone was back, and said the same as the banner | Cleared on reconnect; while the banner shows, only what failed | fixed |
| U14 | P3 | `Add.tsx` | Adding several songs meant searching again each time | The search stays; songs already queued are marked | fixed |
| U15 | P3 | guest, TV | An announcement couldn't be put away, and sat on the lyrics | A close button on phones; the lyrics move down on the TV. It stays until the host takes it down, and the host page now says so | fixed |
| U16 | P3 | guest | Why the queue is in that order wasn't clear; your own skip vote barely showed; a phone on its side showed no song | One line of explanation; a lit key; a flat header | fixed |
| U17 | P3 | host | The guest list looked cut off; two guests with one name looked the same; an unset volume read 70% | "Show all"; when they joined; "Unchanged" on a dimmed slider | fixed |
| U18 | P2 | TV, guest | Nothing said the music was paused | "Paused" on the TV, and in the phone's header in place of Skip | fixed |
| U19 | P2 | `Queue.tsx`, `Tv.tsx` | The order could contradict the votes with no reason given | The row says why: "after Ana's turn", "moved up by the host" | fixed |
| U20 | P2 | guest, TV | A banner made the list jump under your thumb; the TV's lyrics jumped too | The page glides (340 ms); a row that is moving takes no vote meant for another | fixed |
| U21 | P2 | `Tv.tsx` | The record moment ended in a blur of card, lyrics and queue | The card goes, the record lands in its place, then the room comes back | fixed |
| U22 | P2 | guest | Your own song starting was a plain message | The record flies from the queue into the header, and a lit card with the record says it's on | fixed |
| U23 | P3 | guest | The "Added" message covered the new song; a short screen left no room for results; My songs said "none" while yours played; Remove couldn't be undone | Room to scroll; no reactions while searching; "Playing now"; Undo | fixed |
| U24 | P3 | TV, host | The TV announcement was small; the host's volume was unknown until set | Twice the size; the player reports its volume | fixed |
| U25 | P2 | guest, TV | A server restart looked like an empty party for a moment, and announced your song again | The server says it is waiting for the backup; screens keep what they had | fixed |
| U26 | P2 | `Add.tsx` | A guest the host had paused was still invited to add songs | The line says so and the buttons are off, like at the song limit | fixed |
| U27 | P2 | guest | Undo put a song back at the end of the queue | Back in its place, with its votes | fixed |
| U28 | P2 | `tv.css` | Reactions covered the lyrics and the queue; lyrics ran into the cover | Two columns in the free lane; the lyrics stop above the song | fixed |
| U29 | P2 | host | Pause and Skip looked usable with the player offline, and scrolled away on a desktop; no progress bar or covers | Off while offline, always in view, bar and covers added | fixed |
| U30 | P3 | all | Join button below the fold on a phone held sideways; small QR code; "Video only" empty without a video; record off centre on empty screens; a two-line title moved the list; a removed song vanished; three messages for one lost connection | Fixed one by one | fixed |
| U31 | P2 | TV | Reactions from several people piled into a blob, and were hidden during the record moment | The same emoji becomes one with a count, and glows when three or more join in; others wait their turn; they rise beside the record too | fixed |
| U32 | P2 | TV, guest, host | A vote to skip was never explained: the song just ended | "1 of 2 want to skip" on the TV, then "The room voted to skip" on every screen | fixed |
| U33 | P2 | `Add.tsx` | Playlist songs that couldn't be added weren't all mentioned, and weren't marked in the list | Marked beforehand; each one left out is named with its reason | fixed |
| U34 | P3 | guest | Every add left the search; a message covered the button it was about; long titles crowded the header | After the first add you stay; the message sits above the button; long titles are smaller | fixed |
| U35 | P3 | TV, host | No hint of more than five songs; Announcement below the fold | "7 songs waiting"; Announcement comes first | fixed |
| U36 | P2 | guest | The bottom bar jumped 35 px when a song or the tree reaction flew in: the page got wider for a moment | Nothing flying in widens the page | fixed |
| U37 | P2 | TV | Reactions covered the queue, the QR code and each other; "Priya +1" read as one | Smaller, spaced, inside their own lane; a name only when it's one person; the string lights swell when three or more join in | fixed |
| U38 | P3 | TV | Letters like g cut off on the song card; old screen showing through the backup code; small secondary text; the record span on past the end of a song with the party PC away | Taller lines, opaque, larger text, the record stops | fixed |
| U39 | P3 | guest | "The queue is empty" flashed on the first add; an offline vote looked counted; the notice moved the list twice; suggestions shown at the limit; lights over the title in landscape | Waits for the song; refused at once; one size; hidden; hidden | fixed |

S01 still needs the owner: set a new `HOST_PIN` on Render.

## Features added (at most 3)

1. **Plays on through a long internet outage.** The agent used to know only the next song; it now holds the next dozen in order and reports what it played, so nothing repeats. Justified: "the music never stops" is the app's main promise, and home internet is its weakest link.

2. **The record moment on the TV.** When a guest's song starts, their record fills the screen with "Ana's pick" for five seconds. Justified: hearing your own song come on is the payoff of the whole app, and it used to be a small banner.

3. **Songs to tap on "Add a song".** Six from the party playlist, for a guest who has nothing in mind yet. Justified: two reviewers in a row found the first real task of a new guest opening on a page of instructions.

## Decisions

- The `insecure-defaults` plugin needs a workflow runner this session doesn't have, so its checklist is applied by hand.
- The simulation used to give each fake guest its own IP address, which hid B02. All of them now share one.
- `HOST_PIN` and `AGENT_TOKEN` have no built-in values any more. Unset means nobody can sign in, not everybody.
- A backup is merged into a restarted server if it is under 12 hours old; from an older one only the rules, bans and party playlist are taken (B60).
- Accepted: `/tv` has no login, so anyone with the link can open it. It shows only what guests already see.
- `supply-chain-risk-auditor` (web, server, agent): no advisories. Accepted: `qrcode` has had no release in two years (small, no advisories, 43 million downloads a week); `ytmusicapi`'s own CI scored low (pinned version; no alternative).
- `differential-review` by hand: no P0-P2. Accepted: a banned guest can come back under a new name, because there are no accounts. The host can pause requests.
- oxlint's React Compiler rules are off: the app doesn't use the compiler, and the TV keeps its clock in refs so a 4 Hz loop never re-renders the screen.
- `/verify` isn't installed: the browser tests in `web/e2e` and the demo party do that job.
- Accepted (P3): a song started by hand in Pear in the last ten seconds of another is replaced; it can't be told from YouTube's autoplay. An abandoned search still finishes on the server.
- Impeccable's PRODUCT.md answers were inferred from the repo, as asked.
- With the party PC out of reach, the TV's clock and lyrics run on: in a real internet outage the music does too, and stopping the words mid-song would be wrong more often than right. If only Pear is gone, they stop.
- Accepted (P3): YouTube's autoplay can fill in for 15 to 60 s while Pear is failing or very slow, or when several songs in a row can't be played, and for longer while the agent itself is stopped or the internet is out and the next song is one YouTube Music skips. Seen in most of 16 random three-hour parties, which break something every few minutes; the stretches traced (seeds 4, 12, 14, and one in 16) all had one of those causes.
- The browser test for reduced motion looked at one instant and once met the progress bar's 0.01 ms step. It now watches for two seconds and fails on anything longer than a frame.
- Two server tests depended on timing and each failed once on a busy PC: the song limit (whether the first song had started yet) and the restart backup (sent, but not yet read by the agent the test then stops). Both now wait for the exact state they need, and check at least as much as before.
- Accepted (P3), from the seventh review, which found no P0 to P2: (a) refused songs count towards the pause between player commands, so two or more in a row mean up to a minute of autoplay; without it, a YouTube Music that refuses everything for a minute would burn through the guests' queue; (b) a 15 to 30 s network stall across a song change can restart the new song; (c) Next pressed in Pear itself leads to an autoplay song, which is left to finish as a song started by hand (use the host page's Skip); (d) after a long outage with nothing from guests waiting, a playlist song may repeat; (e) a search takes 12 s if YouTube hangs for the server without refusing; (f) a pause in Pear in the last 2 s of a song looks like its end.
