# Build: Party Jukebox (full project, production-ready)

## How I want you to work

1. **Ask first, then go.** Read this whole spec, then ask me every question you need answered, in **one batch**, before writing code (accounts, keys, preferences, anything ambiguous). After I answer, build the **entire project to completion** without stopping to check in. I'll be asleep. Make sensible decisions, write them down in `DECISIONS.md`, and keep going.
2. **Finish it.** Don't stop at a scaffold or an MVP. Done means every feature below works, tests pass, it's deployed or ready to deploy with one command, and there's a launch checklist I can run in 15 minutes.
3. **Commit after each working piece**, with clear messages.
4. The technical choices are yours: stack, structure, libraries, hosting details. I know Python/Django and React well, but pick what's most robust for this. Explain your main choices briefly in the README.

## What it is

A party jukebox for my Christmas party on Dec 25 (around 15–25 guests). Guests scan a QR code on the TV and add songs from their phone. No app to install, no account. Everyone votes on what plays next. Music plays through my **YouTube Music Premium** account on my Windows PC, which is connected to the TV.

It should feel **premium**: smooth, fast, good-looking, and impossible to get confused by, even after a few drinks. It should also be **robust**: if the music stops at a party, it has failed. Reliability beats features.

## Guests can add music by

- **Searching** (YouTube Music catalog).
- **Pasting or sharing a link**: Spotify tracks, YouTube and YouTube Music videos, and their **playlists**. Spotify tracks get matched to the right YouTube Music song: title, artist and duration should line up. Prefer the official audio over music videos, live versions or covers. When you're not sure about a match, show the guest the top candidates to pick from instead of guessing wrong.
- **Sharing straight from the Spotify / YouTube app** wherever the platform allows it (for example, installable web app plus a share target on Android). Where it doesn't (iOS), make copy-link → paste as smooth as possible, for example by detecting a link already on the clipboard.
- **Playlists:** a guest shares a playlist and picks songs from it to add, still within their limit. I (the host) can also set a playlist as the **filler** that plays whenever the guest queue is empty, so there's never silence.

## Party rules (host can change any of these live)

- Up to **5 songs waiting per person**.
- Order is by votes (up minus down), with ties going to the earlier add. Make sure one person's songs can't fill the whole top of the queue.
- **Vote to skip:** the song skips when more than half of the guests active recently vote for it.
- No duplicates: a song that's already queued or played recently gets blocked, with a friendly message.
- Max song length (default 8 min).
- "Christmas only" mode: shows a banner. Auto-filtering is optional; don't block songs on a guess.
- Host can remove songs, move a song to the top, and mute or ban a guest.

## Screens

- **Guest (phone):** pick a name on the first visit (remembered on that device), search or paste, the queue with who added each song and votes, vote to skip on what's playing, "my songs" with a remove option. Friendly messages when a rule blocks something.
- **TV (1080p, viewed from a couch):** now playing (big art, title, artist, "added by", progress), the next 5 songs, a large QR code with "Scan to add a song", a live toast when someone adds a song. It should look like a premium product, not a dashboard.
- **Host (my phone, PIN protected):** play/pause, skip, volume, all the rules, queue moderation, the filler playlist, player connection status, and a **Fallback** button that puts a QR code for my YouTube Music collaborative playlist on the TV (the backup plan).
- Style: festive but classy. Dark evergreen (#10281E), gold (#F2C14E), warm red, subtle string lights. Smooth animations. The guest page has to feel fast on a weak phone signal.

## Video + lyrics on the TV (a big part of the vibe)

- The TV screen should play the song's **music video** full-screen behind everything, with **animated, time-synced lyrics** on top. Think Apple Music lyrics or the Better Lyrics extension: the current line highlighted, smooth scrolling, word-by-word where the data exists. QR code, now playing and up next stay on as a clean overlay.
- Audio comes from the player; the video on the TV is muted visuals. Keep the video and the lyrics in sync with the player's real playback position, and correct drift continuously. Handle music videos whose intro or length differs from the audio track: detect the mismatch and fall back to a non-synced ambient loop or album-art visuals instead of showing out-of-sync lip movement.
- Lyrics: use a free source such as LRCLIB (synced LRC, no key). Add fallbacks if they're worth it. If there are no synced lyrics, show plain lyrics in a slow scroll or hide them gracefully. Never show the wrong song's lyrics: match on title, artist and duration.
- Some videos can't be embedded or will show ads. Detect that and fall back gracefully.
- Host can switch the TV mode live: **Video + lyrics** (default), **Lyrics only** (big karaoke style), **Video only**, **Party info** (big QR + queue). There's also a lyrics size setting for different rooms.

## Playback

- The player is **Pear Desktop** (github.com/pear-devs/pear-desktop, the continuation of th-ch/youtube-music) running on my Windows PC and signed in to Premium, with its **API Server** plugin turned on. Read its real API docs (`/swagger` on the running app, or the source). Don't guess endpoints.
- Feed it one song at a time, just before the current one ends, so votes still decide the order. Playback needs to be gapless or close to it.
- If the player disconnects, reconnect automatically, show the status on the TV and host screens, and keep the guest queue safe. Nothing should crash the server.

## Hosting (production-ready)

- Guests should be able to join from their **phone data or my Wi-Fi**, so the app runs in the cloud (Render, Vercel, Fly, or a mix — your call, pick what handles realtime connections best and tell me why).
- My PC can't be reached from the internet, so the cloud app needs a safe way to control the player at home, such as a small agent on my PC that connects out to the cloud. Design this properly: authenticated, reconnects on its own, and starts with one command or on Windows startup.
- Watch for free tiers that sleep when idle. Make sure the app is awake and instant during the party, and tell me what it costs, if anything.
- Secrets live in environment variables, not in the repo. Add basic abuse protection: rate limits, input limits, so nobody can flood the queue with junk.
- Include deploy config and a short "deploy from zero" guide.

## Testing

- A mock player so everything can be built and tested without my PC.
- Tests for the rules, vote ordering and link matching. Include a set of real Spotify/YouTube links to check matching accuracy, and report the match rate.
- A party simulation script: about 20 fake guests adding songs, pasting links and voting over a simulated few hours, including the player dropping and coming back.
- At the end, a **launch checklist** for me: install Pear, turn on the API Server, start the agent, open the TV page, test from two phones, test the fallback.

## Constraints

- Before you start, tell me about any account or API key I need to create (for example Spotify developer credentials, hosting). Ask in your first batch of questions so I can set them up.
- Unofficial libraries are fine, but isolate them behind clean interfaces so they can be swapped out if YouTube changes something.
- Keep it maintainable. I want to reuse parts of it later (the TV screen and phone-join flow) for my other party game, Jingle Freeze.
