from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from now_spinning.collection.release import Release, Track
from now_spinning.collection.source import (
    WorkLookup,
    WorkSearch,
    WorkSource,
    WorkSourceUnavailable,
)
from now_spinning.collection.work import (
    FiledTrack,
    ReleaseListing,
    Work,
    WorkCredit,
    WorkFacts,
    WorkName,
)
from now_spinning.collection.works import (
    CreditNames,
    Learned,
    LentLengths,
    WorkCache,
    WorkLearning,
    facts_of,
    lengths_of,
)

NOW = datetime(2026, 9, 13, tzinfo=UTC)

HISAISHI = WorkCredit(artist_id="a1", name="久石譲")
HOSONO = WorkCredit(artist_id="a2", name="細野晴臣")
NAUSICAA = "Nausicaä Of The Valley Of The Wind"
SUITE = Work(
    work_id="w1",
    names=("風の谷のナウシカ", "Nausicaä of the Valley of the Wind"),
    credits=(HISAISHI,),
)
OPENING = Work(
    work_id="w2",
    names=(
        "風の谷のナウシカ（オープニング）",
        "Nausicaa of the Valley of the Wind (Opening)",
    ),
    credits=(HISAISHI,),
)
IMAGE_SONG = Work(work_id="w3", names=("風の谷のナウシカ",), credits=(HOSONO,))
GHIBLI = Release(
    discogs_id=35860810,
    title="A Symphonic Celebration",
    artist="Joe Hisaishi, Royal Philharmonic Orchestra",
    tracks=(Track("A1", NAUSICAA, None), Track("A2", "Kiki’s Delivery Service", None)),
)


class FakeLookup(WorkLookup):
    def __init__(
        self,
        works: dict[str, WorkSearch],
        artists: dict[str, tuple[tuple[str, ...], ...]],
        *,
        fail_on: str | None = None,
        failure: Exception | None = None,
        releases: tuple[ReleaseListing, ...] = (),
        tracks: dict[str, tuple[FiledTrack, ...]] | None = None,
    ):
        self._works = works
        self._artists = artists
        self._fail_on = fail_on
        self._failure = failure or ConnectionError("musicbrainz is down")
        self._releases = releases
        self._tracks = tracks or {}
        self.asked: list[str] = []
        self.artists_asked: list[str] = []
        self.releases_asked: list[tuple[str, str]] = []
        self.fetched: list[str] = []

    async def releases_titled(
        self, title: str, artist: str
    ) -> tuple[ReleaseListing, ...]:
        self.releases_asked.append((title, artist))
        return self._releases

    async def release_tracks(self, release_id: str) -> tuple[FiledTrack, ...]:
        self.fetched.append(release_id)
        return self._tracks[release_id]

    async def works_named(self, title: str) -> WorkSearch:
        self.asked.append(title)
        if title == self._fail_on:
            raise self._failure
        return self._works.get(title, WorkSearch(works=(), complete=True))

    async def artists_named(self, name: str) -> tuple[tuple[str, ...], ...]:
        self.artists_asked.append(name)
        return self._artists.get(name, ())


class FakeWorkSource(WorkSource):
    def __init__(self, lookup: FakeLookup):
        self.lookup = lookup
        self.opened_times = 0

    @asynccontextmanager
    async def opened(self) -> AsyncGenerator[WorkLookup]:
        self.opened_times += 1
        yield self.lookup


def _lookup(**works: WorkSearch) -> FakeLookup:
    return FakeLookup(
        {
            NAUSICAA: works.get("nausicaa", WorkSearch((), True)),
            "風の谷のナウシカ": works.get(
                "japanese", WorkSearch((SUITE, IMAGE_SONG), complete=True)
            ),
        },
        {"Joe Hisaishi": (("久石譲", "Joe Hisaishi"),)},
    )


async def test_a_title_every_work_of_which_is_the_artists_is_unambiguous() -> None:
    lookup = _lookup(nausicaa=WorkSearch((SUITE, OPENING), complete=True))

    facts = await facts_of(NAUSICAA, GHIBLI.artist, lookup, CreditNames(lookup))

    assert facts == WorkFacts(
        unambiguous=True, names=(WorkName("風の谷のナウシカ", unambiguous=False),)
    )


async def test_an_other_name_shared_with_no_one_is_unambiguous_itself() -> None:
    lookup = _lookup(
        nausicaa=WorkSearch((SUITE,), complete=True),
        japanese=WorkSearch((SUITE,), complete=True),
    )

    facts = await facts_of(NAUSICAA, GHIBLI.artist, lookup, CreditNames(lookup))

    assert facts == WorkFacts(
        unambiguous=True, names=(WorkName("風の谷のナウシカ", unambiguous=True),)
    )
    assert lookup.asked == [NAUSICAA, "風の谷のナウシカ"]


async def test_a_title_someone_else_also_wrote_a_work_under_is_ambiguous() -> None:
    lookup = FakeLookup(
        {"風の谷のナウシカ": WorkSearch((SUITE, IMAGE_SONG), complete=True)},
        {"Joe Hisaishi": (("久石譲", "Joe Hisaishi"),)},
    )

    facts = await facts_of(
        "風の谷のナウシカ", GHIBLI.artist, lookup, CreditNames(lookup)
    )

    assert facts is not None
    assert not facts.unambiguous
    assert [name.name for name in facts.names] == ["Nausicaä of the Valley of the Wind"]


async def test_a_search_the_source_could_not_complete_is_ambiguous() -> None:
    lookup = _lookup(nausicaa=WorkSearch((SUITE,), complete=False))

    facts = await facts_of(NAUSICAA, GHIBLI.artist, lookup, CreditNames(lookup))

    assert facts is not None
    assert not facts.unambiguous
    assert [name.name for name in facts.names] == ["風の谷のナウシカ"]


async def test_a_work_matched_loosely_is_not_filed_under_the_title() -> None:
    honey = Work(work_id="w9", names=("Money Honey",), credits=(HISAISHI,))
    lookup = _lookup(nausicaa=WorkSearch((honey,), complete=True))

    facts = await facts_of(NAUSICAA, GHIBLI.artist, lookup, CreditNames(lookup))

    assert facts is None


async def test_a_credit_in_another_script_matches_through_the_artists_names() -> None:
    lookup = _lookup(nausicaa=WorkSearch((SUITE,), complete=True))

    facts = await facts_of(NAUSICAA, GHIBLI.artist, lookup, CreditNames(lookup))

    assert facts is not None
    assert facts.unambiguous


async def test_the_credit_is_asked_about_once_however_many_works_are_filed() -> None:
    strangers = tuple(
        Work(f"w{n}", (NAUSICAA,), (WorkCredit(f"a{n}", f"Composer {n}"),))
        for n in range(20)
    )
    lookup = _lookup(nausicaa=WorkSearch(strangers, complete=True))

    credits = CreditNames(lookup)
    await facts_of(NAUSICAA, GHIBLI.artist, lookup, credits)
    facts = await facts_of(NAUSICAA, GHIBLI.artist, lookup, credits)

    assert facts == WorkFacts(unambiguous=False, names=())
    assert lookup.artists_asked == ["Joe Hisaishi", "Royal Philharmonic Orchestra"]


async def test_a_credited_namesake_ranked_first_is_passed_over() -> None:
    lookup = FakeLookup(
        {}, {"Joe Hisaishi": (("Hisaishi Tribute Band",), ("久石譲", "Joe Hisaishi"))}
    )

    names = await CreditNames(lookup).names_of("Joe Hisaishi")

    assert names == ("Joe Hisaishi", "久石譲")


async def test_a_surname_filed_as_an_alias_stands_for_no_namesake() -> None:
    cpe = Work(
        work_id="w2",
        names=("Solfeggietto",),
        credits=(WorkCredit("a3", "Carl Philipp Emanuel Bach"),),
    )
    lookup = FakeLookup(
        {"Solfeggietto": WorkSearch((cpe,), complete=True)},
        {"Johann Sebastian Bach": (("Johann Sebastian Bach", "Bach"),)},
    )

    facts = await facts_of(
        "Solfeggietto", "Johann Sebastian Bach", lookup, CreditNames(lookup)
    )

    assert facts is not None
    assert not facts.unambiguous


def test_the_tracks_own_credit_is_the_one_a_work_is_matched_to() -> None:
    performer_credited = Release(
        discogs_id=1,
        title="Standards",
        artist="Chet Baker",
        tracks=(Track("A1", "My Funny Valentine", None, artists=("Richard Rodgers",)),),
    )
    cache = WorkCache(Path("/nonexistent/never-written.json"))

    pending = cache.unlearned([performer_credited], now=NOW, ttl=timedelta(days=30))

    assert pending == [("Richard Rodgers", "My Funny Valentine")]


def test_the_cache_keeps_what_was_learned_for_the_next_process(tmp_path: Path) -> None:
    facts = WorkFacts(unambiguous=True, names=(WorkName("風の谷のナウシカ", True),))
    WorkCache(tmp_path / "works.json").record(GHIBLI.artist, NAUSICAA, facts, at=NOW)

    reopened = WorkCache(tmp_path / "works.json")

    assert reopened.facts(GHIBLI.artist, NAUSICAA) == facts
    assert reopened.facts(GHIBLI.artist, "Kiki’s Delivery Service") is None


def test_what_was_learned_is_laid_over_the_tracklist(tmp_path: Path) -> None:
    cache = WorkCache(tmp_path / "works.json")
    facts = WorkFacts(unambiguous=True, names=(WorkName("風の谷のナウシカ", True),))
    cache.record(GHIBLI.artist, NAUSICAA, facts, at=NOW)

    [overlaid] = cache.overlay([GHIBLI])

    assert overlaid.tracks[0].work == facts
    assert overlaid.tracks[1].work is None
    assert GHIBLI.tracks[0].work is None


def test_a_title_nothing_is_filed_under_is_not_asked_again_within_the_ttl(
    tmp_path: Path,
) -> None:
    cache = WorkCache(tmp_path / "works.json")
    cache.record(GHIBLI.artist, NAUSICAA, None, at=NOW)

    pending = cache.unlearned(
        [GHIBLI], now=NOW + timedelta(days=1), ttl=timedelta(days=30)
    )

    assert pending == [(GHIBLI.artist, "Kiki’s Delivery Service")]


def test_what_was_learned_is_asked_again_once_the_ttl_passes(tmp_path: Path) -> None:
    cache = WorkCache(tmp_path / "works.json")
    cache.record(GHIBLI.artist, NAUSICAA, WorkFacts(), at=NOW)
    cache.record(GHIBLI.artist, "Kiki’s Delivery Service", None, at=NOW)

    pending = cache.unlearned(
        [GHIBLI], now=NOW + timedelta(days=31), ttl=timedelta(days=30)
    )

    assert pending == [
        (GHIBLI.artist, NAUSICAA),
        (GHIBLI.artist, "Kiki’s Delivery Service"),
    ]


def test_a_title_on_two_records_is_asked_about_once() -> None:
    twice = Release(
        discogs_id=2,
        title="Again",
        artist=GHIBLI.artist,
        tracks=(Track("A1", NAUSICAA, None),),
    )
    cache = WorkCache(Path("/nonexistent/never-written.json"))

    pending = cache.unlearned([GHIBLI, twice], now=NOW, ttl=timedelta(days=30))

    assert [title for _, title in pending] == [NAUSICAA, "Kiki’s Delivery Service"]


async def test_a_pass_learns_every_title_the_cache_lacks(tmp_path: Path) -> None:
    lookup = _lookup(nausicaa=WorkSearch((SUITE, OPENING), complete=True))
    source = FakeWorkSource(lookup)
    cache = WorkCache(tmp_path / "works.json")
    learning = WorkLearning(
        cache, source, ttl=timedelta(days=30), wall_clock=lambda: NOW
    )

    learned = await learning.learn([GHIBLI])

    assert learned.count == 3
    assert lookup.asked == [NAUSICAA, "風の谷のナウシカ", "Kiki’s Delivery Service"]
    assert source.opened_times == 1
    assert cache.lengths(GHIBLI.discogs_id) is None
    assert cache.lengths_learned_at(GHIBLI.discogs_id) == NOW
    assert cache.facts(GHIBLI.artist, NAUSICAA) == WorkFacts(
        unambiguous=True, names=(WorkName("風の谷のナウシカ", unambiguous=False),)
    )
    assert cache.learned_at(GHIBLI.artist, "Kiki’s Delivery Service") == NOW
    assert learning.overlay([GHIBLI])[0].tracks[0].work is not None


async def test_a_title_that_fails_on_its_own_is_skipped_and_the_pass_goes_on(
    tmp_path: Path,
) -> None:
    lookup = FakeLookup(
        {"Kiki’s Delivery Service": WorkSearch((), complete=True)},
        {"Joe Hisaishi": (("久石譲", "Joe Hisaishi"),)},
        fail_on=NAUSICAA,
    )
    cache = WorkCache(tmp_path / "works.json")
    cache.record_lengths(GHIBLI.discogs_id, None, at=NOW)
    learning = WorkLearning(
        cache, FakeWorkSource(lookup), ttl=timedelta(days=30), wall_clock=lambda: NOW
    )

    learned = await learning.learn([GHIBLI])

    assert (learned.count, learned.stopped) == (1, False)
    assert cache.learned_at(GHIBLI.artist, NAUSICAA) is None
    assert cache.learned_at(GHIBLI.artist, "Kiki’s Delivery Service") == NOW


async def test_the_source_refusing_stops_the_pass_and_keeps_what_it_learned(
    tmp_path: Path,
) -> None:
    lookup = FakeLookup(
        {NAUSICAA: WorkSearch((SUITE,), complete=True)},
        {"Joe Hisaishi": (("久石譲", "Joe Hisaishi"),)},
        fail_on="Kiki’s Delivery Service",
        failure=WorkSourceUnavailable("refused"),
    )
    cache = WorkCache(tmp_path / "works.json")
    learning = WorkLearning(
        cache, FakeWorkSource(lookup), ttl=timedelta(days=30), wall_clock=lambda: NOW
    )

    learned = await learning.learn([GHIBLI])

    assert (learned.count, learned.stopped) == (1, True)
    assert cache.facts(GHIBLI.artist, NAUSICAA) is not None
    assert cache.learned_at(GHIBLI.artist, "Kiki’s Delivery Service") is None


async def test_a_pass_with_nothing_to_learn_opens_no_connection(tmp_path: Path) -> None:
    cache = WorkCache(tmp_path / "works.json")
    cache.record(GHIBLI.artist, NAUSICAA, None, at=NOW)
    cache.record(GHIBLI.artist, "Kiki’s Delivery Service", None, at=NOW)
    cache.record_lengths(GHIBLI.discogs_id, None, at=NOW)
    source = FakeWorkSource(_lookup())
    learning = WorkLearning(
        cache, source, ttl=timedelta(days=30), wall_clock=lambda: NOW
    )

    assert await learning.learn([GHIBLI]) == Learned()
    assert source.opened_times == 0


VINYL = ReleaseListing("v", "A Symphonic Celebration", ('12" Vinyl',), track_count=2)
CD = ReleaseListing("c", "A Symphonic Celebration", ("CD",), track_count=2)
DIGITAL = ReleaseListing("d", "A Symphonic Celebration", ("Digital Media",), 29)
SAME = (
    FiledTrack("Nausicaä of the Valley of the Wind", 600_000),
    FiledTrack("Kiki's Delivery Service", None),
)
OTHER = (FiledTrack("Princess Mononoke", 400_000), FiledTrack("Ponyo", 300_000))


def _release_lookup(
    *listings: ReleaseListing, **tracks: tuple[FiledTrack, ...]
) -> FakeLookup:
    return FakeLookup({}, {}, releases=listings, tracks=tracks)


async def test_a_pressing_listing_the_same_tracks_lends_its_lengths() -> None:
    lookup = _release_lookup(VINYL, v=SAME)

    lent = await lengths_of(GHIBLI, lookup)

    assert lent == LentLengths(by_position={"A1": 600_000}, formats=('12" Vinyl',))
    assert lookup.releases_asked == [("A Symphonic Celebration", "Joe Hisaishi")]


async def test_vinyl_is_fetched_before_any_other_medium() -> None:
    lookup = _release_lookup(CD, VINYL, c=SAME, v=SAME)

    lent = await lengths_of(GHIBLI, lookup)

    assert isinstance(lent, LentLengths)
    assert lookup.fetched == ["v"]


async def test_a_pressing_with_another_track_count_is_never_fetched() -> None:
    lookup = _release_lookup(DIGITAL)

    assert await lengths_of(GHIBLI, lookup) == "no_release"
    assert lookup.fetched == []


async def test_a_pressing_listing_other_tracks_lends_nothing() -> None:
    lookup = _release_lookup(CD, c=OTHER)

    assert await lengths_of(GHIBLI, lookup) == "tracklist_differs"


async def test_no_more_than_a_few_pressings_are_fetched() -> None:
    listings = tuple(
        ReleaseListing(str(n), "A Symphonic Celebration", ("CD",), 2) for n in range(5)
    )
    lookup = _release_lookup(*listings, **{str(n): OTHER for n in range(5)})

    await lengths_of(GHIBLI, lookup)

    assert len(lookup.fetched) == 3


def test_learned_lengths_fill_blank_durations_and_never_a_listed_one(
    tmp_path: Path,
) -> None:
    cache = WorkCache(tmp_path / "works.json")
    cache.record_lengths(GHIBLI.discogs_id, {"A1": 600_000, "A2": 200_000}, at=NOW)
    listed = replace_track_duration(GHIBLI, "A2", 210_000)

    [overlaid] = cache.overlay([listed])

    assert [track.duration_ms for track in overlaid.tracks] == [600_000, 210_000]
    assert [track.duration_learned for track in overlaid.tracks] == [True, False]


def replace_track_duration(
    release: Release, position: str, duration_ms: int
) -> Release:
    from dataclasses import replace

    return replace(
        release,
        tracks=tuple(
            replace(track, duration_ms=duration_ms)
            if track.position == position
            else track
            for track in release.tracks
        ),
    )


def test_only_a_release_with_a_blank_duration_has_lengths_to_learn(
    tmp_path: Path,
) -> None:
    cache = WorkCache(tmp_path / "works.json")
    timed = replace_track_duration(replace_track_duration(GHIBLI, "A1", 1), "A2", 2)

    assert cache.unlearned_lengths(
        [GHIBLI, timed], now=NOW, ttl=timedelta(days=30)
    ) == [GHIBLI]


def test_learned_lengths_are_kept_for_the_next_process(tmp_path: Path) -> None:
    WorkCache(tmp_path / "works.json").record_lengths(
        1, {"A1": 5}, formats=("CD",), at=NOW
    )

    reopened = WorkCache(tmp_path / "works.json")

    assert reopened.lengths(1) == {"A1": 5}
    assert reopened.lengths_learned_at(1) == NOW


async def test_a_pass_learns_the_lengths_of_a_release_listing_none(
    tmp_path: Path,
) -> None:
    lookup = FakeLookup({}, {}, releases=(VINYL,), tracks={"v": SAME})
    cache = WorkCache(tmp_path / "works.json")
    cache.record(GHIBLI.artist, NAUSICAA, None, at=NOW)
    cache.record(GHIBLI.artist, "Kiki’s Delivery Service", None, at=NOW)
    learning = WorkLearning(
        cache, FakeWorkSource(lookup), ttl=timedelta(days=30), wall_clock=lambda: NOW
    )

    learned = await learning.learn([GHIBLI])

    assert learned.count == 1
    assert cache.lengths(GHIBLI.discogs_id) == {"A1": 600_000}
    assert learning.overlay([GHIBLI])[0].tracks[0].duration_ms == 600_000


async def test_a_sides_last_track_is_never_lent_a_length() -> None:
    both = (
        FiledTrack("Nausicaä of the Valley of the Wind", 600_000),
        FiledTrack("Kiki's Delivery Service", 540_000),
    )
    lookup = _release_lookup(VINYL, v=both)

    lent = await lengths_of(GHIBLI, lookup)

    assert isinstance(lent, LentLengths)
    assert lent.by_position == {"A1": 600_000}
