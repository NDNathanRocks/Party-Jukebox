# Party simulation report

`python sim/party_sim.py --hours 1.0 --speed 24` on 2026-12-13 21:46: **PASS**

## Timeline

```
[0h00] 20 guests joined
[0h09] CHAOS: player disconnects for ~2 sim-minutes
[0h18] CHAOS: agent loses its connection to the cloud
[0h27] CHAOS: player disconnects for ~2 sim-minutes
[0h30] status: queue=32 playing=Take On Me (guest) silence=0s
[0h33] CHAOS: cloud server restarts (state must come back from the agent)
[0h35] restored guests/queue: before=(20, 32) after=(20, 32)
[0h42] CHAOS: agent loses its connection to the cloud
[0h48] CHAOS: player disconnects for ~2 sim-minutes
```

## Results

| Metric | Value |
|---|---:|
| simulated hours | 1.0 |
| songs started by player | 14 |
| guest songs played | 13 |
| songs accepted | 50 |
| still queued at end | 28 |
| removed by guests | 7 |
| lost songs | 0 |
| autoplay intrusions | 0 |
| silence seconds while player up | 0 |
| player down seconds | 364 |
| max waiting per guest seen | 5 |
| server errors logged | 0 |

## Guest actions and rule outcomes

| Outcome | Count |
|---|---:|
| added | 50 |
| removed | 7 |
| restore_ok | 1 |
| rule:duplicate_playing | 2 |
| rule:duplicate_queued | 192 |
| rule:duplicate_recent | 43 |
| rule:limit | 8 |
| rule:too_long | 8 |
| search_401 | 2 |
| vote | 412 |
