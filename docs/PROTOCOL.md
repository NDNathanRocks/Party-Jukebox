# Agent ↔ server protocol

The agent connects to `wss://<server>/ws/agent` with `Authorization: Bearer <AGENT_TOKEN>`. Every message is a JSON object with a `type` field.

## Agent → server

| type | fields | when |
|---|---|---|
| `hello` | `agent_version`, `player` (`pear` or `mock`), `player_connected`, `snapshot` (last saved party or null) | first message after connecting |
| `player_status` | `connected` | Pear came up or went down |
| `track` | `video_id`, `title`, `artist`, `duration`, `album`, `thumbnail`, `position`, `is_playing` | a new song started (or re-announced after a reconnect) |
| `position` | `position`, `is_playing`, `seeked?` | about once a second, and on play/pause/seek |
| `ack` | `id`, `ok`, `error?` | reply to `cmd` |
| `rpc_result` | `id`, `result` or `error` | reply to `rpc` |
| `pong` | `t` | reply to `ping` |

## Server → agent

| type | fields | meaning |
|---|---|---|
| `cmd` | `id`, `action`, `args` | `queue_next` / `play_now` (`video_id`, `title`, `artist`, `duration`), `next`, `play`, `pause`, `volume` (`volume`), `seek` (`seconds`) |
| `snapshot` | `data` | full party state; the agent saves it to `%LOCALAPPDATA%\PartyJukebox\agent-state\snapshot.json`. `filler` may be `{"same": true, "index": n}`, meaning "keep the playlist you have, at index n" |
| `next_hint` | `track` or null | what should play next if the agent has to decide alone (cloud unreachable) |
| `rpc` | `id`, `method`, `args` | catalogue fallback: `search_songs`, `search_videos`, `get_video`, `get_playlist` |
| `ping` | `t` | heartbeat every 15 seconds; the server drops an agent that's silent for 45 seconds |

## Client WebSocket (`/ws?role=guest|tv|host`)

The server pushes `state` (tailored per role), `event` (`added`, `now_playing`, `skipped`), `pos` (TV and host only) and `media` (TV only: lyrics and video for the current song). Clients send `ping` with `t` every 15 seconds and get back `pong` with `server_time`, which is used for clock sync.
