# Design

A jukebox in a dark room, mid-party, any time of year: a midnight-blue cabinet, a row of marquee lamps, paper title strips printed in red.

## The parts that make it ours
- **Title strip.** Every song, everywhere, is a strip of cream paper with a thin red border and a red rule between title and artist. Songs nobody can act on (the party playlist, just played) are blank strips the cabinet shows through. The next song's strip is lit.
- **Key.** Votes are push-keys that go down when pressed and stay lit in gold while your vote counts.
- **Record.** Now playing is a record peeking out of its sleeve. It turns at 33 1/3 while the music plays and stops when it stops.
- **Marquee lamps** along the top, all one warm colour. The light only runs along them on the TV.

The host page is the same cabinet with fewer ornaments: panels, no paper.

## Tokens
All in `web/src/shared/base.css`. Don't write a colour, radius, shadow or duration anywhere else. The TV sizes its type and spacing in `vh`, because it is read from a distance and scales with the screen: nothing under 2vh.

- **Colour.** Night (four steps) for the cabinet; mist for text; haze for quiet text; gold for the one thing to press or the thing that's on; paper, ink and print for strips; red for warnings and the backup plan.
- **Type.** Young Serif for song titles and headings, Figtree for everything else. Both ship with the app.
- **Corners.** 4 px for paper and keys (cut, not moulded), 8 px for panels, round only for lamps and switches.

## Motion
- Press feedback in 110 ms, state changes in 200 ms, things that travel in 460 ms, on one ease-out curve.
- Lists move when their order changes, because that is the vote working.
- **One big moment:** when a guest's song starts, their record fills the TV with "Ana's pick", then settles into its place. On the phone, the added song's strip drops into the queue.
- Only transform and opacity animate while music plays. Nothing waits for an animation.
- Reduced motion: the same moments, without the travel.

## Words
Plain and short. Say what happened and what to do next. No blame, no codes, no exclamation marks on errors.

## Never
Emoji as icons (reactions are content), spinners where a skeleton fits, browser prompts, one-sided accent bars, cards inside cards, blur over moving video.
