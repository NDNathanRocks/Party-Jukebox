# Agent ↔ server protocol

The agent connects to `wss://<server>/ws/agent` with `Authorization: Bearer <AGENT_TOKEN>`. Every message is a JSON object with a `type` field.

## Agent → server

| type | fields | when |
|---|---|---|
| `hello` | `agent_version`, `player` (`pear` or `mock`), `player_connected`, `empty` (Pear is up but has no song loaded), `catalog` (it can search YouTube Music for the server), `snapshot` (last saved party or null), `played_offline` (ids of songs that started since it last heard from the server) | first message after connecting |
| `player_status` | `connected` | Pear came up or went down |
| `empty` | | Pear is up but has no song loaded: it was just started. The server plays the song that was on again |
| `track` | `video_id`, `title`, `artist`, `duration`, `album`, `thumbnail`, `position`, `is_playing` | a new song started (or re-announced after a reconnect) |
| `volume` | `volume` (0-100) | after connecting, and when it changes |
| `position` | `position`, `is_playing`, `seeked?` | on play, pause and seek (the mock player: every second too) |
| `ack` | `id`, `ok`, `error?` | reply to `cmd` |
| `rpc_result` | `id`, `result` or `error` | reply to `rpc` |
| `pong` | `t` | reply to `ping` |

Only one agent is connected at a time. A newer one replaces the older, whose socket is closed with code 4000; since version 1.2 the replaced agent stands by, and steps back in when `/healthz` says no agent is connected.

## Server → agent

| type | fields | meaning |
|---|---|---|
| `cmd` | `id`, `action`, `args` | `queue_next` / `play_now` (`video_id`, `title`, `artist`, `duration`), `next`, `play`, `pause`, `volume` (`volume`). The agent also knows `seek` (`seconds`), which the server doesn't use |
| `snapshot` | `data` | full party state, sent within a quarter second of a change (3 s for votes); the agent saves it to `%LOCALAPPDATA%\PartyJukebox\agent-state\snapshot.json`. `filler` may be `{"same": true, "index": n}`, meaning "keep the playlist you have, at index n" |
| `next_hint` | `track` or null, `tracks` (the next dozen, in order) | what should play if the agent has to decide alone (cloud unreachable). Agents before 1.1 only read `track` |
| `rpc` | `id`, `method`, `args` | catalogue fallback: `search_songs`, `search_videos`, `get_video`, `get_playlist` |
| `ping` | `t` | heartbeat every 15 seconds; the server drops an agent that's silent for 45 seconds |

## Client WebSocket (`/ws?role=guest|tv|host`)

Guests and the host say who they are in their first message, within 5 seconds: `{"type": "auth", "guest_id": …}` or
`{"type": "auth", "token": …}`. The TV needs nothing. (`?guest_id=` and `?token=` still work for tools, and are kept out of the logs.) A host with a bad login is closed with code 4401 and has to sign in again; one that was too slow to say who it is gets 4408 and just tries again.

The server pushes `state` (tailored per role), `event` (`added`, `now_playing`, `skipped`, `unavailable`), `pos` (TV and host only), `media` (TV and host only: lyrics and video for the current song), `reaction` (TV only: `emoji`, `by`) and `resync` (TV only: line the video up again). Clients send `ping` with `t` every 15 seconds and get back `pong` with `server_time`, which is used for clock sync.
