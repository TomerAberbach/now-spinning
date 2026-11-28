# The collection

The collection is the releases you own, fetched from your Discogs collection.
Every [identification](identification.md) is searched for in it, so a track
resolves to the pressing on the platter, its side and its position, rather than
to whatever the identifier named. [The playhead](playhead.md) holds the readings
a find answers. The collection is cached beside the config, fetched again on a
schedule, and fetched for additions while a record plays when the collection
lacks that record. [Durations](durations.md) measured on the platter are laid
over its tracklists, and where the companies that made a record are feeds
[facts](facts.md) and the panel.

## What is fetched

A release is one pressing's entry in your Discogs collection: its artist, its
title and its tracklist. A track is one tracklist entry, with a position such as
`A1` and, where Discogs lists one, a published duration. Discogs's index tracks
(a composition of several movements) are flattened into their movements, and a
heading with no position is dropped. A release Discogs credits to "Various", as
it credits a compilation, has no artist, so everywhere that shows a release's
artist shows its title alone.

A release also keeps its formats: each entry of its vinyl as Discogs lists it,
with how many sides it holds, and its size and speed where Discogs lists them. A
side is pressed in the format that counts it, taking the sides in tracklist
order across the formats in turn, so the C and D sides of an LP sold with a 7"
are the 7"'s. Most LPs list neither size nor speed.

Only releases in a vinyl format are fetched, because a CD or a download never
plays on the turntable and each release fetched costs a request against
Discogs's rate limit. A release Discogs no longer serves, because it was merged
or deleted, is skipped and journaled.

The collection is the token owner's unless `usernames` lists others. Listed
collections are merged, so a household with two Discogs accounts is searched
across them. Any collection other than the token owner's must be public on
Discogs.

## When it is fetched

| Fetch     | Reads                                     | Effect                         |
| --------- | ----------------------------------------- | ------------------------------ |
| Full      | Every page of the collection              | Replaces the whole set         |
| Additions | The newest page, sorted by the date added | Appends whatever the set lacks |

Only the full fetch pulls edits to an existing release through, such as a
corrected duration, so the full fetch stays on a schedule however often
additions run.

At startup:

| Found                                                                          | What happens                                             |
| ------------------------------------------------------------------------------ | -------------------------------------------------------- |
| A cache whose full fetch is within `cache_ttl_hours`, for the same `usernames` | The cache is loaded                                      |
| No such cache                                                                  | A full fetch runs, and its result is saved               |
| That fetch fails, and an expired cache exists                                  | The expired cache is loaded and the failure is journaled |
| That fetch fails, and no cache exists                                          | The process exits with the error                         |

```mermaid
flowchart TD
    running([Process running]) --> due{TTL elapsed since<br/>the last full fetch?}
    due -- yes --> full[Full fetch]
    due -- no --> hup{SIGHUP received?}
    hup -- yes --> full
    hup -- no --> unknown{Identification not<br/>in the collection?}
    unknown -- yes --> additions[Additions fetch]
```

While the process runs, a full fetch repeats every `cache_ttl_hours`, counted
from the last full fetch rather than from the start of the process, so a process
restarted more often than the [TTL](https://en.wikipedia.org/wiki/Time_to_live)
still fetches on time. A full fetch that fails keeps the current collection,
journals the failure, and retries after fifteen minutes, or after the TTL where
that is shorter.

`SIGHUP` forces a full fetch. Send one after editing a release on Discogs, for
example after correcting durations from the durations report:

```bash
sudo systemctl kill -s HUP now-spinning
```

An identification the collection has no reading for triggers an additions fetch,
so a record bought this afternoon is recognized this afternoon. Saving what it
found leaves the next full fetch due when it was. The identification is held
until the fetch completes and then searched for again. Additions fetches are
spaced at least `min_additions_interval_s` apart.

## The caches

Every cache is a JSON file under `cache_dir`, which resolves against the config
file's directory. The collection is written to `discogs.json` each time a fetch
succeeds, as Discogs published it. The overlays are computed on load and never
written back, so a cache always holds what Discogs served. Each cache is written
crash-safely, because a Pi loses power when its plug is pulled.

| File               | Holds                                                                    |
| ------------------ | ------------------------------------------------------------------------ |
| `discogs.json`     | The releases, as fetched, with when the last full fetch was and for whom |
| `durations.json`   | Observed durations                                                       |
| `musicbrainz.json` | What was learned about works and durations                               |
| `places.json`      | Where the companies that made the records are                            |

## Rate limits

Discogs allows sixty requests a minute per token. Every request under your
token, including a company's page looked up for a place, is spaced a second from
the last, and a refusal is waited out before the fetch fails. A request that
exceeds `timeout_s` fails the fetch, which retries after fifteen minutes, or
after the TTL where that is shorter.

## Finding

A query is what the collection is asked: the artist and title of the
identification, and its duration where the identifier measured one. The search
of the collection for a query is a find, and it answers readings: one release
and track the identification could be, likeliest first, with at most one reading
per release. Two pressings under the same master produce one reading each. The
playhead, the tracked position within the side, holds them all until a track
only one of them has settles which is on the platter.

```mermaid
flowchart TD
    query([Artist, title, duration]) --> admit[Score every track's title<br/>against the query title]
    admit --> bar{Best score at least<br/>min_title_similarity?}
    bar -- no --> none([No readings])
    bar -- yes --> tie[Keep the tracks tied<br/>with the best score]
    tie --> artist[Keep those whose credit<br/>agrees best with the artist]
    artist --> duration[Keep those within twenty seconds<br/>of the length, closest first, then the<br/>tracked position, then tracklist order]
    duration --> one([One reading per release])
```

Title similarity admits a track. Artist agreement and duration agreement then
rule readings out, because they are evidence about the identification. The track
the playhead expects next and tracklist order only select among what is left, so
an expectation that is wrong this once never removes the answer the next
identification can settle on.

### Titles

Before comparison, a title is normalized: lowercased, accents and typographic
quotes folded, `&` read as "and", and whitespace collapsed. A title is then
searched in several forms, and the form scoring highest answers:

- As given, along with the title without its parentheses, each part of a medley
  split on `/`, and the title a qualifier such as `(from "Cabaret")` credits it
  to.
- Without its trailing qualifier, the part a dash or parentheses set off, such
  as `- Live` or `(Radio Edit)`. This form answers only where it scores higher
  than the qualified form, because without the qualifier a record with a studio
  take on one side and a live take on the other produces a reading for both.
- The qualifier alone, where it is three words or longer, because a soundtrack
  lists the piece's own name that way:
  `Main Theme - Nausicaä Of The Valley Of The Wind`.

A medley's title finds a track that is one of its parts, and the reading records
which part. The medley is a longer performance than the track, so its duration
is never adopted as the track's, and a part after the first is anchored an
unknown distance into it.

### Artists

An identification credits every featured artist, and a release credits the
primary artist alone, so whole-word containment counts as full agreement:
`Miles Davis` agrees with `Miles Davis, John Coltrane`. Where Discogs credits a
track to its own artist, the better of the track's credit and the release's is
used, because the identifier may name either. Discogs's same-name suffix, as in
`Couch (15)`, is stripped.

### Durations

A pressing and a master of one performance differ by a few seconds, and a
different edit differs by far more, so a track whose published duration is
within twenty seconds of the identification's duration outranks one that is not.
Duration ranks readings only where every reading has a published duration,
because a blank one is unmeasured rather than distant. A learned duration is
another pressing's and ranks nothing here.

## Works

A work is the composition a track is a performance of, as MusicBrainz files it.
With `[musicbrainz] enabled`, the process learns what MusicBrainz files under
each track's title, one title at a time in the background, and lays it over the
tracklist. Learning fixes these failures to find a track by its title:

- A cover of an orchestral piece is identified as the pianist's take, and the
  sleeve credits the composer. Where every work filed under the title is the
  credited artist's, the title alone names their work whoever performs it, and
  the reading is admitted on the title.
- A track is listed in English on the sleeve and identified under its Japanese
  title. MusicBrainz files a work under every name it has, so a track is
  searched by each other name of its work as well as its own title.

An other name is used only where it is unambiguous: every work filed under that
name is the credited artist's. A name shared with other works, such as
`Prelude`, is a common word and would admit them.

Learning runs as a pass over every title nothing was learned about within
`cache_ttl_days`. What a pass learns reaches the find when the pass ends, and a
pass runs again after each fetch, so a record bought this afternoon is found by
its works this afternoon. The same pass learns durations for a release whose
tracklist lists none.

## Places

A company that made a record is looked up on Discogs and turned into a point on
the map once. A fact about where a record was pressed or recorded looks up that
plant or studio, and the panel's origins screen looks up the companies of every
stage of a record's making. The points are kept in `places.json` until they are
renewed. A look-up that fails is not remembered. After three failures in a row
the rest are left unasked, because they would fail the same way, and the next
fact or screen asks about them again.

## Reading what Discogs serves

`scripts/discogs <release-id>` prints a release's tracklist and credits as the
process parses them, and `--raw` prints the whole document. Use it when a track
produces no reading and you suspect the tracklist rather than the identifier.

## Appendix: in the code

- `now_spinning/collection/__init__.py` builds the collection from the config
  and the caches, and implements `durations-report`.
- `now_spinning/collection/live.py`, `LiveCollection`: the fetch schedule, the
  additions requests, the overlays, and the collection cache write. The
  observed-duration overlay is inside matching because tie-breaking ranks on
  duration, and it is rebuilt only when a fetch replaces the list or a learning
  pass learns something.
- `now_spinning/collection/source.py`: the `ReleaseSource`, `ContactSource` and
  `WorkSource` interfaces, and `AsPublished`, the type of a fetched or cached
  list.
- `now_spinning/collection/discogs/`: the Discogs API alone. `api.py` holds the
  rate limit and the two waits on a refusal, `documents.py` the parsing, the
  master lookup for the original year, the master id that groups a release's
  pressings, the vinyl formats, and `formats_are_vinyl`.
- `now_spinning/collection/musicbrainz/`: the MusicBrainz API alone, with its
  rate limit of one request a second per address, its backoff and query syntax.
- `now_spinning/collection/pacing.py`, `Pacer`: the spacing of requests under
  one token or address.
- `now_spinning/collection/cache.py`, `JsonReleaseCache` and
  `load_or_fetch_collection`: the startup decision, and the format version a
  cache records so an older one is discarded and fetched again.
- `now_spinning/collection/matching.py`, `find`: the search and the tie-break.
  `now_spinning/collection/titles.py`: normalization and the title forms.
- `now_spinning/collection/works.py`, `WorkLearning` and `WorkCache`: learning
  and the work overlay. `work.py` holds the types.
- `now_spinning/collection/places.py` and `geocode.py`: the place cache and the
  geocoder that the fact finder and the origins screen use.
- `now_spinning/analyze/resolve.py`: where identifications are turned into
  queries and the best resolution is picked.
- `now_spinning/config.py`: `DiscogsConfig` and `MusicBrainzConfig`.
- `now_spinning/files.py`: the crash-safe cache write, and the in-memory
  fallback when a cache cannot be written.
- Journal entry kinds: `collection.loaded`, `collection.fetched`,
  `collection.fetch_failed`, `collection.fetch_requested`,
  `collection.additions`, `collection.no_additions`,
  `collection.additions_failed`, `collection.awaiting_new`,
  `collection.cache_stale`, `collection.release_unavailable`,
  `cache.unwritable`, `cache.writable`, `work.learned`, `work.pass`,
  `work.learn_failed`, `work.pass_failed`.
- Tests: `tests/collection/` (`test_live.py`, `test_cache.py`,
  `test_collection.py`, `test_titles.py`, `test_works.py`, `discogs/`,
  `musicbrainz/`), `tests/analyze/test_resolve.py`.
