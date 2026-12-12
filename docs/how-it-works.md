# How it works

Now Spinning combines the turntable's sound with a music recognition service and
the tracklists in your Discogs collection. Together they let it follow a record
from the needle drop to the end of the last side.

```mermaid
flowchart LR
    A[Sound] --> B[What the turntable<br/>is doing]
    B --> C[What is playing]
    D[ACRCloud] --> C
    E[Your Discogs<br/>collection] --> C
    C --> F[Panel, web app,<br/>webhook, history]
```

## Hearing the turntable

Ten times a second, Now Spinning measures how loud the turntable is. It measures
only the frequencies where most music is, because a turntable's rumble and a
groove's hiss are loudest outside them.

Loud sound that lasts is music. Silence is ambiguous: a gap between tracks, a
quiet passage, the end of a side, and a lifted needle can all sound alike. A
needle in a groove makes a faint noise that a lifted needle doesn't. How faint
depends on the turntable and the record, so Now Spinning measures your setup
with nothing playing and compares against that.

## Naming the track

Once enough music has played, Now Spinning sends a short clip to
[ACRCloud](https://www.acrcloud.com), which recognizes it by its acoustic
fingerprint. If ACRCloud doesn't recognize it, Now Spinning tries again later in
the track. Some of those clips are slightly sped up or slowed down, because few
turntables spin at exactly the right speed.

ACRCloud names a song, which may be on many records. Now Spinning looks for it
in your Discogs collection to find the record, side, and track. Titles often
differ between the two, so it allows for differences such as "(Remastered)" or a
medley. [MusicBrainz](https://musicbrainz.org) helps with covers and titles in
other languages.

If you own two records with the same recording, it shows the likelier one, and
corrects that if a later track is on only the other. If the record isn't in your
collection, it checks Discogs for new additions.

## Following the side

Once a track is identified, Now Spinning has the tracklist and the needle's
place in it. It follows the rest of the side without asking ACRCloud about every
track:

- A silence near the end of a track is a gap, so the next track is playing.
- A silence in the middle of a track is a quiet passage, so nothing changed.
- A silence at the end of the last track is the end of the side.

When the sound and the tracklist disagree, it asks ACRCloud again. This happens,
for example, when one track runs into the next without a gap.

The meaning of a silence is clear only once the music returns or stays away, so
some updates arrive a few seconds late.

All of this requires each track's duration, and Discogs often lists none. Now
Spinning measures tracks as they play and uses those durations next time. Until
then, it uses durations from ACRCloud or MusicBrainz.

## When a side ends

**The fact** is something you couldn't learn from the sleeve or from listening,
such as where the record was pressed or which other record of yours has the same
song. Now Spinning finds every fact that is true of the record and sets aside
the ones it told you recently. From the rest, it picks the subject that hasn't
come up for the longest, and then the fact that is true of the fewest records.

**The suggestion** is the record you have left unplayed the longest. A tie goes
to the record most like the one you just played, then to one that suits the time
of day, then to the one you rated higher. A record that was suggested recently
goes behind the others.

## What leaves your network

- ACRCloud receives the clips of what is playing.
- Discogs receives requests for your collection and for the companies that made
  your records. It also serves the covers in the web app.
- MusicBrainz receives the titles and artists in your collection.
- [Nominatim](https://nominatim.org) receives those companies' addresses, to
  place them on a map.
- Your webhook, if you set one up, receives what is playing.

## Credits

Collection data is from [Discogs](https://www.discogs.com). This application
uses Discogs’ API but is not affiliated with, sponsored or endorsed by Discogs.
‘Discogs’ is a trademark of Zink Media, LLC.

The places of companies are from Nominatim, ©
[OpenStreetMap contributors](https://www.openstreetmap.org/copyright), under the
Open Database License. City data is from [GeoNames](https://www.geonames.org),
under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Map data is
from [Natural Earth](https://www.naturalearthdata.com). The panel's vinyl icons
are by [pool party](https://thenounproject.com/creator/makingface/) from the
Noun Project, under [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).
The fonts are DM Serif Display, Instrument Serif, Instrument Sans, and JetBrains
Mono, under the [SIL Open Font License](https://openfontlicense.org).
