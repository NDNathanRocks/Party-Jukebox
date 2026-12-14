# Party simulation report

`python sim/party_sim.py --hours 1.0 --speed 24` on 2026-12-14 02:18: **PASS**

## Timeline

```
[0h00] 20 guests joined
[0h09] CHAOS: player disconnects for ~2 sim-minutes
[0h18] CHAOS: agent loses its connection to the cloud
[0h27] CHAOS: player disconnects for ~2 sim-minutes
[0h30] status: queue=35 playing=Sleigh Ride (guest) silence=0s
[0h33] CHAOS: cloud server restarts (state must come back from the agent)
[0h35] restored guests/queue: before=(20, 34) after=(20, 34)
[0h42] CHAOS: agent loses its connection to the cloud
[0h48] CHAOS: player disconnects for ~2 sim-minutes
[1h00] status: queue=24 playing=Step Into Christmas (guest) silence=0s
```

## Results

| Metric | Value |
|---|---:|
| simulated hours | 1.0 |
| songs started by player | 15 |
| guest songs played | 14 |
| songs accepted | 53 |
| still queued at end | 24 |
| removed by guests | 13 |
| lost songs | 0 |
| autoplay intrusions | 0 |
| silence seconds while player up | 0 |
| player down seconds | 376 |
| max waiting per guest seen | 5 |
| server errors logged | 0 |

## Guest actions and rule outcomes

| Outcome | Count |
|---|---:|
| added | 53 |
| removed | 13 |
| resolve_401 | 2 |
| restore_ok | 1 |
| rule:duplicate_playing | 3 |
| rule:duplicate_queued | 174 |
| rule:duplicate_recent | 58 |
| rule:limit | 5 |
| rule:slow_down | 3 |
| rule:too_long | 7 |
| search_401 | 3 |
| vote | 477 |
| vote_409 | 3 |
