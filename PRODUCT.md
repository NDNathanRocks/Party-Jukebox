# Product

Inferred from the repository (README, DECISIONS, SPEC), not from an interview.

**What it is.** A shared jukebox for a house party. Guests scan a code on the TV and pick songs from their phones, the room votes on the order, and the music never stops.

**Who uses it**
- *Guests*, standing up, one hand free, noisy room, often mid-conversation. Many will use it once. No app, no account.
- *The room*, reading the TV from a couch three metres away.
- *The host*, on a phone in a kitchen, fixing something quickly.

**What makes it worth using.** Any song, from Spotify or YouTube links or search; the order is everyone's; the video and lyrics are in step with the music; it survives dropped phones, a sleeping server and an internet outage.

**Must hold**
- A song request is never lost. The music never goes silent.
- Free tiers only.
- Everything a guest needs is one tap away, and works with a weak signal.
- WCAG 2.2 AA, 44 px targets, reduced motion honoured.

**Words we use.** Queue, up next, pick ("Ana's pick"), party playlist (what plays when nobody has asked), party PC. Not "filler", "agent" or "fallback" on screen.

## Platform
web: phones (`/`, `/host`), a 1920x1080 TV (`/tv`)
