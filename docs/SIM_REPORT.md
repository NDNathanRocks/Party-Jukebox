# Party simulation report

`python sim/party_sim.py --hours 3.0 --speed 24.0` on 2026-12-13 05:47: **CHECK**

## Timeline

```
[0h01] 20 guests joined
[0h27] CHAOS: player disconnects for ~2 sim-minutes
[0h30] status: queue=31 playing=Mistletoe (guest) silence=8s
[0h54] CHAOS: agent loses its connection to the cloud
[1h00] status: queue=25 playing=Africa (guest) silence=8s
[1h21] CHAOS: player disconnects for ~2 sim-minutes
[1h30] status: queue=19 playing=White Christmas (guest) silence=8s
[1h39] CHAOS: cloud server restarts (state must come back from the agent)
[1h41] restored guests/queue: before=(20, 17) after=(20, 18)
[2h01] status: queue=14 playing=Driving Home for Christmas (guest) silence=8s
[2h06] CHAOS: agent loses its connection to the cloud
[2h24] CHAOS: player disconnects for ~2 sim-minutes
[2h31] status: queue=14 playing=Holly Jolly Christmas (guest) silence=8s
```

## Results

| Metric | Value |
|---|---:|
| simulated hours | 3.0 |
| songs started by player | 48 |
| guest songs played | 45 |
| songs accepted | 87 |
| still queued at end | 18 |
| removed by guests | 23 |
| lost songs | 0 |
| autoplay intrusions | 1 |
| silence seconds while player up | 8 |
| player down seconds | 407 |
| max waiting per guest seen | 5 |
| server errors logged | 0 |

## Guest actions and rule outcomes

| Outcome | Count |
|---|---:|
| added | 87 |
| http_error:ReadError | 1 |
| removed | 23 |
| restore_ok | 1 |
| rule:duplicate_playing | 16 |
| rule:duplicate_queued | 316 |
| rule:duplicate_recent | 238 |
| rule:too_long | 20 |
| search_401 | 2 |
| vote | 1169 |
| vote_409 | 7 |
