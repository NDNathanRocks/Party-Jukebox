# Launch checklist (about 15 minutes)

Do this once in the next few days, and again on **Dec 25, about an hour before guests arrive**.

| | |
|---|---|
| Guest page | https://party-jukebox-gkzm.onrender.com |
| TV | https://party-jukebox-gkzm.onrender.com/tv |
| Host | https://party-jukebox-gkzm.onrender.com/host (PIN: the `HOST_PIN` you set on Render) |
| Render dashboard | https://dashboard.render.com/web/srv-dcf998nf3r2c73854n9g |

Pear Desktop is already installed (v3.12.1, it appears as "YouTube Music" in the Start menu), and `agent\agent.env` already holds the server address and agent token.

## 0. Before deploying the December 23 version (3 minutes, once)

This version has no built-in PIN or agent token: anything not set on Render locks everyone out, you included.

- [ ] Render dashboard → **Environment**: check that `HOST_PIN` and `AGENT_TOKEN` are both set, and that `AGENT_TOKEN` matches `agent\agent.env`.
- [ ] Give `HOST_PIN` a **new** value. The old one was printed in this public repo, so treat it as known.
- [ ] After deploying, close the agent window and start `agent\start-agent.cmd` again, so the PC runs the new agent too.

## 1. Player (3 minutes)

- [ ] Open **Pear Desktop** and make sure you're signed in to YouTube Music **Premium** (no ads).
- [ ] Check that **Plugins → API Server** is on (port 26538, auth None).
- [ ] Optional: in Pear's settings, turn on "Start at login". Turn **off** any crossfade or "skip silence" plugin if you notice odd transitions.
- [ ] Set Windows output to the TV/speakers and the volume to about 70% in Pear.

## 2. Agent (2 minutes)

- [ ] Double-click `agent\start-agent.cmd` (a minimized window titled "Party Jukebox agent"). The first run may take about 30 seconds.
- [ ] Optional, to start it automatically at Windows login: `powershell -ExecutionPolicy Bypass -File agent\install-startup.ps1`
- [ ] Open https://party-jukebox-gkzm.onrender.com/healthz. You want `"agent":true,"player":true`.
  If the free server was asleep, the first load takes about 50 seconds. After that the agent keeps it awake.

## 3. TV (2 minutes)

- [ ] On the TV's PC, open https://party-jukebox-gkzm.onrender.com/tv in Chrome or Edge, then **double-click for fullscreen** (or press F11).
- [ ] Click once anywhere on the page so the browser allows the muted video to autoplay.
- [ ] If Pear has nothing loaded, the filler playlist ("Christmas Hits") starts by itself within a few seconds. If Pear is sitting **paused** on a song (it was left paused on "Last Christmas" after tonight's test), press **Play** on `/host` or in Pear: the jukebox never overrides a pause you made.
- [ ] The TV shows the song, lyrics, the video where an in-sync official one exists, and the QR code.

## 4. Two phones (5 minutes)

- [ ] **Phone A (on Wi-Fi):** scan the TV's QR code, enter a name, search "jingle bell rock", add it. A toast appears on the TV within a second.
- [ ] **Phone B (mobile data, Wi-Fi off):** scan, join, and paste a Spotify song link (in Spotify: Share → Copy link, then tap **Paste link**). Add it.
- [ ] On phone A, vote up phone B's song: the order changes on both phones and on the TV.
- [ ] On both phones, tap **Skip**. With 2 active guests, 2 votes are needed, and the next song starts.
- [ ] Android: open the guest page in Chrome → menu → **Add to Home screen**. In Spotify, Share → **Jukebox** should then open the add screen with the song.

## 5. Host screen (2 minutes)

- [ ] On your phone, open `/host` and enter your PIN (the `HOST_PIN` you set on Render). Check that all three status dots are lit.
- [ ] Try **Pause** then **Play**, and move the volume slider.
- [ ] Under **TV**, switch the screen to **Lyrics only**, then back to **Video and lyrics**. Pick a lyrics size that reads well from the couch.
- [ ] **Calibrate timing** with the real speakers on: during a song with clear vocals, watch the TV. If both the lyrics and the video run ahead of what you hear, tap **More** on *Speaker delay* (0.25 s per tap) until they line up; Bluetooth speakers and soundbars usually need 0.25–0.5 s. Then, only if one of them is still off, nudge *Lyrics* or *Video* on its own.
- [ ] Under **TV → Backup plan**, tap **Show the backup code on the TV** (your collaborative playlist is pre-filled), check the TV, then hide it again.

## 6. Resilience spot-check (1 minute, optional)

- [ ] Close the agent window. The TV says the player is reconnecting while the current song keeps playing. Start the agent again, and everything resumes.

## On the night

- If something goes really wrong: on `/host`, under **TV → Backup plan**, tap **Show the backup code on the TV**. Guests add songs to your collaborative YouTube Music playlist, and you play that playlist in Pear directly.
- If the music stopped: check that Pear is open, then look at the `/host` status dots. The agent restarts itself. Its log is `%LOCALAPPDATA%\PartyJukebox\agent-state\agent.log` (paste that into the File Explorer address bar).
- Announcements ("Dinner's ready!") go out from `/host`.
- Run `.venv\Scripts\python sim\party_sim.py` any time to re-run the 3-hour simulated party (about 8 minutes).
