# Link matching report

Generated 2026-12-13 05:11 against the live YouTube Music catalogue.
Cases: **168** (160 Spotify tracks from 4 public playlists, 8 YouTube links).

| Outcome | Count | Share |
|---|---:|---:|
| Auto-matched correctly | 155 | 92.3% |
| Asked guest, right song offered | 3 | 1.8% |
| Asked guest, right song not offered | 7 | 4.2% |
| Auto-matched WRONG | 2 | 1.2% |
| Nothing found / error | 1 | 0.6% |

**Match rate (guest ends up with the right song): 94.0%**  
Auto-match precision (when we don't ask): 98.7%
Median lookup time: 0.7s

Grading is automatic: title (ignoring '- Remastered', '(feat. ...)'), primary artist and duration (+-4 s) must line up, with no live/remix/karaoke/cover variant the source didn't have.

## Misses and questions

| Playlist | Source | Outcome | Got |
|---|---|---|---|
| Christmas Hits | 2000 Miles - Spotify Singles Holiday / Freya Skye (209s) | asked_miss | 2000 Miles / Kylie Minogue (215s) / Snow Angels (From "ZOMBIES 4: Dawn of the Vampires") / Freya Skye, Malachi Barton (208s) / Who I Thought I Knew / Freya Skye |
| Christmas Hits | Run Rudolph Run - Spotify Singles Holiday / Mark Ambor (156s) | asked_miss | Run Rudolph Run / Bryan Adams (163s) / Run Rudolph Run / Chuck Berry (165s) / Run Run Rudolph / Russell Dickerson (155s) |
| Christmas Hits | Merry Christmas Darling - Spotify Singles Holiday / NIKI (158s) | asked_miss | All i want for christmas is a new president / the Darlings (159s) / Merry Christmas Darling (Single Version) / Carpenters (186s) / merry christmas darling / Eli |
| All Out 2000s | Meet Me Halfway / Black Eyed Peas (284s) | asked_miss | Meet Me Halfway / The Black Eyed Peas (290s) / Meet Me Halfway / eyeroze, Melodyz Town (276s) / Meet me halfway / Made famous by Black Eyed Peas (337s) |
| All Out 2000s | Californication / Red Hot Chili Peppers (330s) | wrong | Californication / Red Hot Chili Peppers (322s) |
| All Out 80s | Hungry Like the Wolf - 2009 Remaster / Duran Duran (221s) | asked_miss | Hungry Like the Wolf / Duran Duran (210s) / Hungry Like the Wolf (Night Version) [2009 Remaster] (Night Version; 2009 Remaster) / Duran Duran (312s) / Hungry Li |
| All Out 80s | Heaven / Bryan Adams (243s) | missing | Couldn't find that Spotify song. Is the link complete? |
| All Out 80s | Heaven Is A Place On Earth / Belinda Carlisle (247s) | asked_ok | Heaven Is A Place On Earth (Official Music Video) / Belinda Carlisle (244s) / Heaven Is A Place On Earth / Belinda Carlisle (248s) / Heaven Is a Place on Earth  |
| All Out 80s | Maneater / Daryl Hall & John Oates (273s) | asked_ok | Maneater / Daryl Hall, John Oates (274s) / Maneater / Union of Sound (281s) / Out Of Touch (Official HD Video) / Daryl Hall & John Oates (274s) |
| All Out 80s | Summer Of '69 / Bryan Adams (216s) | asked_miss | Summer of 69 (Classic Version) / Bryan Adams (249s) / Bryan Adams - Summer Of 69 (Official Music Video) / Bryan Adams (208s) / Summer of '69 / Harley's Studio B |
| All Out 80s | Dancing In the Dark / Bruce Springsteen (245s) | wrong | Dancing In the Dark / Bruce Springsteen (240s) |
| All Out 80s | Could You Be Loved / Bob Marley & The Wailers (237s) | asked_ok | Could You Be Loved (Official Music Video) / Bob Marley & The Wailers (241s) / Could You Be Loved / Bob Marley (237s) / Could You Be Loved / The Revival (235s) |
| All Out 80s | You Make My Dreams (Come True) / Daryl Hall & John Oates (191s) | asked_miss | You Make My Dreams (Come True) / John Oates, Daryl Hall (191s) / You Make My Dreams / Vermillon League (189s) / You Make My Dreams (From "The Wedding Singer") / |
