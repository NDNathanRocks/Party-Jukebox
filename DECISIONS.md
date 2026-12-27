# Decisions

These are the calls made while building overnight (Dec 13), each with the reasoning. Anything here can be changed.

## Hosting and cost

- **Render, free web service, Docker runtime. Cost: $0.** You asked for no paid items. Render runs one long-lived process with real WebSockets and deploys on every push to `main`. Vercel was ruled out because its serverless model doesn't fit long-lived WebSockets. Fly needs a card and a CLI login.
- **Free-tier sleeping:** Render's free tier spins down after 15 minutes with no inbound traffic, and the next visitor then waits about 50 seconds. Two things prevent that:
  1. The home agent sends `GET /healthz` every 4 minutes and holds a WebSocket open, so **the server stays awake while the agent runs**. Start the agent (or let it auto-start) a while before guests arrive.
  2. The launch checklist has you open the TV page early, which also warms the server.
- **Free-tier hours:** 750 instance-hours a month. One service running 24/7 in December uses 744, so it fits. If another free service in the workspace also stays awake all month, stop the agent when there's no party.
- **No disk on the free tier, so restarts are survivable instead:** within a quarter second of any change (3 seconds for votes) the server pushes a full snapshot of the party (guests, queue, votes, rules, history, filler) to the agent, which writes it to `%LOCALAPPDATA%\PartyJukebox\agent-state\snapshot.json` (outside OneDrive; the big filler playlist is only resent when it changes). If the server restarts or redeploys, it comes back empty, the agent reconnects and offers the snapshot, and the server restores it. Guests keep their identity because it's stored on their phone. The simulation tests this.
- **Single process, in-memory state.** For 25 guests this is simpler and faster than a database, and the snapshot covers durability. Don't scale the service past 1 instance.

## Playback (Pear Desktop)

- Endpoints come from Pear's source (`src/plugins/api-server`, v3.12.1). They're listed at the top of `agent/jukebox_agent/players/pear.py`.
- **One song ahead:** 12 seconds before the current song ends, the server's *conductor* takes the top of the vote-ordered queue, locks it (shown as "Up next" and no longer votable), and sends `POST /api/v1/queue {insertPosition: INSERT_AFTER_CURRENT_VIDEO}`. Pear then plays it natively when the current song ends, so the transition is gapless and votes decide right up to the last moment.
- **Verified against your running Pear tonight:** with a long queue, `INSERT_AT_END` lands beyond the part of the queue Pear has loaded and can't be jumped to. So "play now" always inserts after the current song, then calls `next`, or jumps by index if nothing is loaded yet.
- **Autoplay protection:** if YouTube's autoplay sneaks in after one of our songs (because a hand-off was missed), the conductor replaces it with the guest queue within about 3 seconds. A song you start yourself in Pear, in the middle of another, is left to finish. One started in the last ten seconds of a song can't be told from autoplay, so it is replaced.
- **Pausing:** if you pause, from the host screen or in Pear, the conductor stops advancing until you press Play.
- **Offline autopilot:** the server keeps the agent told what should play next. If the internet drops near the end of a song, the agent queues that song into Pear itself, so the music never stops and autoplay never takes over. When the connection returns, the server recognises the song and takes over again.
- **Player or agent disconnects:** a hand-off that might not have landed goes back into the queue, still next in line, so nothing is lost. The TV and host screens show the status, the guest page shows "your songs are safe", and everything reconnects on its own with backoff.

## Party rules (all changeable live from /host)

- **5 songs waiting per person.** A song stops counting once it starts playing.
- **Ordering:** score (up minus down), ties to the earlier add, host pins on top.
- **Fairness:** of any 5 songs in a row, one person gets at most 2, and never two in a row, while someone else has a song waiting. Songs that already played count, so whoever is waiting gets their turn as the evening goes on. One exception: a song may follow another by the same person if it has more votes than that one had. The rule looks only at whose songs came before and at the votes, so the order shown is the order played. Nothing is ever dropped, only reordered.
- **Vote to skip:** "active recently" means anyone who joined, voted, added, or had the page open (a WebSocket ping every 15 seconds) in the last 10 minutes. The song skips when votes exceed 50% of active guests: 3 of 4, or 4 of 6.
- **Duplicates:** blocked by video id *and* by normalised title + primary artist, so a "Remastered" re-upload still counts as a duplicate. "Played recently" means the last 90 minutes. Filler songs don't block guest requests. A guest who asks for the playlist song that is already lined up gets the credit for it. Search still shows every version of a song, since a remix or a live cut may be exactly what someone wants.
- **Tonight's theme:** a few words the host can set ("80s and 90s"), shown on the TV and phones. It never blocks songs. (Until Dec 26 this was a "Christmas songs only" switch.)
- **Ban:** removes the guest's songs and votes, and blocks them by their device identity. Someone determined could rejoin by clearing site data. That's acceptable for a house party.
- **Downvotes** are on by default, and there's a switch for them.

## Adding music

- **Search** uses YouTube Music song results through `ytmusicapi` with no account. It falls back to video results when a song search finds almost nothing.
- **Spotify links** are read through the official Web API when keys are set (it gives ISRC codes, which are searched directly), otherwise through Spotify's public embed page, which needs no key. Since late 2024, Spotify's API blocks new apps from reading Spotify-owned playlists, but the embed page still works for them. Both are used, in that order.
- **Matching** scores candidates on title, artist, duration and type, preferring official audio. It penalises live, remix, karaoke, cover, sped-up and lyric uploads unless the source has them too. When the matcher isn't confident (`server/app/catalog/matcher.py`), the guest sees the top candidates to pick from. Live report: right song 94%, auto-pick precision 98.7%. Most of the misses are "Spotify Singles" recordings that exist only on Spotify.
- **YouTube music video links** are mapped to the official audio track when that can be done confidently, and the video is remembered for the TV.
- **Playlists:** the guest picks songs from the list, and the per-person limit still applies. Spotify playlist songs are matched only when picked, which keeps it fast.
- **Sharing:**
  - On Android, the guest page is an installable PWA with a Web Share Target, so "Share → Party Jukebox" works from Spotify and YouTube.
  - On iOS, which doesn't support share targets, there's a big **Paste link** button. iOS shows its paste bubble, so it's one tap. Pasting into the box also resolves immediately.
  - If clipboard permission is already granted (some Android setups), a copied link is offered automatically.
- **Filler** defaults to Spotify's "Throwback Party", shuffled, and its songs are matched in the background at startup. You can change it from `/host`.
- **Search fallback:** if YouTube ever throttles Render's datacenter IP, the server asks the home agent to run the lookup from your home connection. It's the same interface, so it switches automatically.

## TV: video and lyrics

- **Video:**
  - The video plays only when it's an official music video whose length is within 2 seconds of the audio track, from the artist's own or Vevo channel.
  - Uploads whose title marks them as lyric, translation, cover, live, instrumental or visualizer videos are rejected (a fan lyric video slipped through tonight before this rule).
  - Anything else shows ambient visuals made from blurred album art. This is deliberate: no out-of-sync lips.
- **Sync:**
  - The TV computes the audio position from the player's reports plus a clock offset to the server, measured over the WebSocket.
  - Every 250 ms it corrects drift: playback-rate nudges for small drift (0.12–0.7 s), a seek beyond that.
  - An ad or a wrong cut shows up as a duration mismatch; the video hides, and after about 25 seconds it gives up for that song.
  - Embed errors (101/150) fall back to album art immediately. YouTube captions are forced off.
- **Lyrics:**
  - LRCLIB (free, no key). Accepted only when title, primary artist and duration (±3 s) all match, so the wrong song's lyrics never show.
  - Word-by-word highlighting where LRCLIB has enhanced LRC data, otherwise line-by-line.
  - Plain (unsynced) lyrics scroll slowly. With no lyrics, the area stays empty.
  - No second lyrics source was added; the free alternatives are scraped and fragile.
- **Modes** (from `/host`): Video + lyrics (default), Lyrics only (big karaoke), Video only, Party info (big QR + queue). Lyrics size: S, M, L, XL.

## Security and abuse

- Secrets live only in Render env vars and in git-ignored `.env.local` / `agent/agent.env`. **The GitHub repo is public**, so that matters, and it was checked before pushing.
- **Host:** the PIN (`HOST_PIN`) is case-insensitive and gets a signed token that lasts 3 days. PIN attempts are rate-limited per address, and wrong ones are capped across all addresses together.
- **Agent:** a 256-bit bearer token over `wss://`. Pear's API is only called on `localhost`.
- **Rate limits** per guest and per IP: adds 8 a minute, searches 40, resolves 20, votes 90. Limits per address are far higher, since a whole house shares one. On top of that, a 300-song queue cap and input length limits on every field.
- Guests can only act through server-resolved song refs; the client can't inject arbitrary titles. Guest ids are secret and never shown to other guests.

## Things I left out, and why

- **Christmas auto-filtering:** the spec said not to block songs on a guess.
- **Accounts or a database:** not needed for one night, and the snapshot covers restarts.
- **Custom domain:** the default `*.onrender.com` address is on the QR code.

## TV video: use YouTube Music's own song/video pairs (added Dec 13)
Party test showed the TV mostly fell back to art: the search-based video finder only accepted videos within
2 s of the song's length, and official videos often have a longer intro or ending, so most were rejected.
Pear's signed-in queue carries, for each song, the official video YouTube Music pairs with it plus a
`segmentMap` (which part of the song lines up with which part of the video; the data behind YTM's Song/Video
toggle). The agent now reads the queue after each song change or hand-off and sends these pairs to the server
(`video_pairs`), which prefers them over its own search, and the TV maps the song position through the map.
Search stays as the fallback for songs without a pair. Anonymous ytmusicapi calls don't return these pairs,
which is why it has to come from Pear.

## Song timing: the agent's own clock, smoothed on the TV, plus host nudges (added Dec 13)
Measured against real Pear 3.12.1: it sends **no** POSITION_CHANGED during playback (its progress-bar
watcher no longer sees YouTube Music's updates) and `GET /song` / PLAYER_INFO can carry stale positions
and even a stale song. The video ran ahead and the lyrics fell behind after a stale re-send.
- The agent now times each song from VIDEO_CHANGED on its own clock and only lets Pear's whole-second
  positions (play/pause, or position events if a future Pear sends them) move it when they disagree by more
  than 1.5 s, i.e. a real seek or stall. Re-sent PLAYER_INFO for the song already playing is ignored.
- The TV eases small corrections in (at most 15% speed) instead of jumping, and the video nudges at about ±10%
  playback speed instead of 0.75×/1.25×.
- Host *Lyrics timing* / *Video timing* (±5 s, 0.25 s steps) cover delays software cannot see: audio buffering
  at song start and speaker latency (Bluetooth, soundbars).
- Lyrics: YouTube Music's own line-timed lyrics (Musixmatch, timed to the exact recording Pear plays) first,
  LRCLIB as fallback.
- Not done: reading the exact position from Pear's player through Chromium's local debugging port
  (`--remote-debugging-port`). It would be millisecond-accurate but needs Pear started with that switch, which
  opens a local control port into the signed-in YouTube Music session; left for the host to decide.

## Search from the party PC, and a lighter TV (added Dec 13)
- **Search where the player is.** The cloud server is in the US; YouTube Music lists songs under different ids per
  country and blocks some (Katy Perry's "Firework" came back as an id blocked here). All catalogue lookups now go
  to the agent's catalogue first (5 s limit) and fall back to the server's own. Guest search runs both in
  parallel: the cloud's ranking (an anonymous search here ranked covers above Katy Perry for "firework"), with each
  song swapped for the party PC's copy of it, then the PC's other results. Unplayable songs that still slip
  through are swapped for another upload at play time.
- **TV rendering:** the garland's 26 blurred, animated SVG bulbs (a full repaint every frame) became a static
  SVG plus gradient glows that only animate opacity (compositor-only); the 60 px-blurred background no longer
  zooms forever and isn't painted under a playing video; no `backdrop-filter` over the video; lyrics re-render
  only when the line or sung word changes (was every line, 12×/s); only the progress bar ticks each second.
- **Agent:** state and log moved out of the repo folder (OneDrive re-synced the snapshot on every save) to
  `%LOCALAPPDATA%\PartyJukebox\agent-state` (old token and snapshot are copied over); the server only resends the
  ~140 KB filler playlist when it changes; Pear's queue (over 1 MB by the evening) is read once per hand-off.

## Never wait on a hand-off the player skipped (added Dec 13)

Seen on the night of the 13th: a party-playlist song was region-blocked in a way YouTube Music only reveals
when that song's turn comes. It was accepted into Pear's queue, then silently skipped. The server kept
waiting for it, so it handed nothing else over. Autoplay ran for 7 songs, the guests' songs never played,
and every skip pressed Pear's own "next", which just moved autoplay along.

- **A miss is noticed at once.** If the player starts anything other than the song we handed it, the
  hand-off is cleared. A party-playlist song is dropped. A guest's song goes back on top for one more try
  through `play_now`, which checks that the song started. A second miss counts as unplayable: another upload
  of the song is swapped in, or the song is taken out and the TV says why.
- **Autoplay gives way to anything of ours,** guest songs first, then the party playlist. Before, it only
  gave way to guest songs, and only straight after one of our songs.
- **Skips always start our pick directly** (`play_now`) instead of trusting Pear's "next". Only one skip runs
  at a time, and a vote names the song it's for, so two guests crossing the line together (or a late tap)
  can't skip two songs. A skip that hits a player hiccup is retried by the server; nobody has to tap again.
- **Faster switches.** Measured on Pear 3.12.1: `POST /next` answers 204 and does nothing. Every skip used to
  wait out a 6 s timeout before falling back to selecting the queue entry, so most switches took 9 to 20 s.
  The agent now selects the entry straight away (`PATCH /queue`), and "next" also means "select the entry
  after the current one". A live host skip now takes 1.7 to 1.8 s from tap to the new song on screen.
- **Pear's queue stays small.** It only ever grew (239 songs, 3.8 MB per read), and Pear's page eventually
  locked up at 100% CPU and ignored commands until it was restarted. The agent trims already-played songs
  off the front of the queue (keeps 25).
- **A slow player isn't a dead song.** Only "it played something else instead" counts as a miss. "No
  response" just backs off (4, 8, 16, then 30 s) so a struggling Pear isn't hammered.
- **One socket per page.** A TV or phone waking up could open a second socket while the first was still
  connecting, so events like "Ana added …" showed twice. POSTs that aren't safe to repeat, like "add", are
  no longer retried blindly on a weak signal.

## Premium pass (added Dec 23)

- **The backup is merged, not only restored.** Phones rejoin a restarted server before the party PC does, which used
  to make the server look "not empty" and drop the backup. The first agent to connect after a start now has its
  backup merged in, and phones ask for their old guest id back. A backup over 12 hours old is from another evening: only
  the rules, bans and the party playlist come back from it, not its songs, votes or announcement.
- **Limits per address are sized for a house.** Everyone at a party shares one public address, so limits per address
  are generous and the tight ones are per guest.
- **No built-in PIN or token.** A missing setting locks people out instead of letting everyone in.
- **The TV's backdrop is painted once.** A live 60 px blur was recomputed on each frame of a cross-fade: 24 fps at the
  moment a song changed, on integrated graphics. The art is now drawn on a 64x36 canvas and stretched: 112 fps or more.
- **Look:** a jukebox. Songs are paper title strips, votes are keys that light, now playing is a record in its sleeve.
  The tokens are in `web/src/shared/base.css`; [DESIGN.md](DESIGN.md) says how they're meant to be used.
- **What the host does after a restart beats the backup.** Rules, the announcement, the backup plan, the party playlist
  and bans that the host changed before the party PC was back are kept; everything else comes from the backup.
- **The shared cap on wrong PINs doesn't apply to the party PC's own address**, or to one that signed in before. Without
  that, anyone could lock the host out by guessing. The cap per address still applies to everyone.

## Dec 26, 2026: after the Christmas party

- **A song and its music video are one song.** YouTube Music has a Song/Video switch. On Video, a song we ask for plays
  as its official video, under another id. The agent took that for a different song and started it again, forever: on
  Dec 25 that made the jukebox unusable. Now either id counts as the song that was asked for, and the position is
  converted to the song's own time, so lyrics and the TV's video stay in step.
- **No song is started more than three times in a row without coming on.** Then it is passed over, whatever the reason:
  one song must never hold up the queue or the skip button.
- **No Christmas.** Midnight blue instead of evergreen, marquee lamps instead of string lights. The old default playlist,
  "Christmas Hits", is ignored when it comes from the old settings or an old backup, because nobody chose it there. A
  host can still pick it on `/host`, and then it stays.

## A Windows app for everyone (added Dec 27)

- **On the host's PC, on their Wi-Fi only.** No accounts to make, and guests can't look in after they leave. So there is deliberately no tunnel and no "join from anywhere" switch. The price: plain http, so no one-tap paste and no Android share target.
- **Guarded twice.** The app answers only this PC and its own subnet, and refuses other Host and Origin headers. The firewall rule allows `LocalSubnet` on every profile, because Windows 11 labels most home Wi-Fi "Public".
- **The TV opens on `localhost`, never `127.0.0.1`.** YouTube refuses to play many official videos on a page whose address is a number (error 150). A TV with its own browser has to use the number, so it shows album art more often.
- **Pear's settings.** Its API plugin is off by default and, once on, listens on every network. "Connect" turns it on for this PC only, with Pear closed (it writes its settings when it quits) and a backup beside them. Settings we don't recognise are never written to.
- **Pear's tokens expire when it restarts,** because it makes a new signing key each time unless one is saved. It accepts the connection first and turns the token away after (close code 1008), so the agent now asks for a new token when it sees that.
- **Updates are announced, not installed:** the program isn't signed yet.
