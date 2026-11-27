from datetime import UTC, datetime, timedelta
from pathlib import Path

from now_spinning.collection.release import Release, Track
from now_spinning.collection.source import WorkSearch, WorkSource, WorkSourceUnavailable
from now_spinning.collection.work import (
    FiledRelease,
    FiledTrack,
    Work,
    WorkCredit,
    WorkFacts,
    WorkName,
)
from now_spinning.collection.works import (
    Learned,
    LentDurations,
    Lookups,
    WorkCache,
    WorkLearning,
    durations_of,
    facts_of,
)


async def test_a_title_every_work_of_which_is_the_artists_is_unambiguous() -> None:
    lookup = _lookup(nausicaa=WorkSearch((SUITE, OPENING), complete=True))

    facts = await facts_of(NAUSICAA, GHIBLI_CREDIT, Lookups(lookup))

    assert facts == WorkFacts(
        unambiguous=True, names=(WorkName("風の谷のナウシカ", unambiguous=False),)
    )


async def test_an_other_name_shared_with_no_one_is_unambiguous_itself() -> None:
    lookup = _lookup(
        nausicaa=WorkSearch((SUITE,), complete=True),
        japanese=WorkSearch((SUITE,), complete=True),
    )

    facts = await facts_of(NAUSICAA, GHIBLI_CREDIT, Lookups(lookup))

    assert facts == WorkFacts(
        unambiguous=True, names=(WorkName("風の谷のナウシカ", unambiguous=True),)
    )
    assert lookup.asked == [NAUSICAA, "風の谷のナウシカ"]


async def test_a_title_someone_else_also_wrote_a_work_under_is_ambiguous() -> None:
    lookup = FakeWorkSource(
        {"風の谷のナウシカ": WorkSearch((SUITE, IMAGE_SONG), complete=True)},
        {"Joe Hisaishi": (("久石譲", "Joe Hisaishi"),)},
    )

    facts = await facts_of("風の谷のナウシカ", GHIBLI_CREDIT, Lookups(lookup))

    assert facts is not None
    assert not facts.unambiguous
    assert [name.name for name in facts.names] == ["Nausicaä of the Valley of the Wind"]


async def test_a_search_the_source_could_not_complete_is_ambiguous() -> None:
    lookup = _lookup(nausicaa=WorkSearch((SUITE,), complete=False))

    facts = await facts_of(NAUSICAA, GHIBLI_CREDIT, Lookups(lookup))

    assert facts is not None
    assert not facts.unambiguous
    assert [name.name for name in facts.names] == ["風の谷のナウシカ"]


async def test_a_work_matched_loosely_is_not_filed_under_the_title() -> None:
    honey = Work(names=("Money Honey",), credits=(HISAISHI,))
    lookup = _lookup(nausicaa=WorkSearch((honey,), complete=True))

    facts = await facts_of(NAUSICAA, GHIBLI_CREDIT, Lookups(lookup))

    assert facts is None


async def test_a_credit_in_another_script_matches_through_the_artists_names() -> None:
    lookup = _lookup(nausicaa=WorkSearch((SUITE,), complete=True))

    facts = await facts_of(NAUSICAA, GHIBLI_CREDIT, Lookups(lookup))

    assert facts is not None
    assert facts.unambiguous


async def test_the_credit_is_asked_about_once_however_many_works_are_filed() -> None:
    strangers = tuple(
        Work((NAUSICAA,), (WorkCredit(f"Composer {n}"),)) for n in range(20)
    )
    lookup = _lookup(nausicaa=WorkSearch(strangers, complete=True))

    lookups = Lookups(lookup)
    await facts_of(NAUSICAA, GHIBLI_CREDIT, lookups)
    facts = await facts_of(NAUSICAA, GHIBLI_CREDIT, lookups)

    assert facts == WorkFacts(unambiguous=False, names=())
    assert lookup.artists_asked == ["Joe Hisaishi", "Royal Philharmonic Orchestra"]


async def test_a_credited_namesake_ranked_first_is_passed_over() -> None:
    lookup = FakeWorkSource(
        {}, {"Joe Hisaishi": (("Hisaishi Tribute Band",), ("久石譲", "Joe Hisaishi"))}
    )

    names = await Lookups(lookup).names_of("Joe Hisaishi")

    assert names == ("Joe Hisaishi", "久石譲")


async def test_a_surname_filed_as_an_alias_stands_for_no_namesake() -> None:
    cpe = Work(
        names=("Solfeggietto",),
        credits=(WorkCredit("Carl Philipp Emanuel Bach"),),
    )
    lookup = FakeWorkSource(
        {"Solfeggietto": WorkSearch((cpe,), complete=True)},
        {"Johann Sebastian Bach": (("Johann Sebastian Bach", "Bach"),)},
    )

    facts = await facts_of("Solfeggietto", "Johann Sebastian Bach", Lookups(lookup))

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
    WorkCache(tmp_path / "works.json").record(GHIBLI_CREDIT, NAUSICAA, facts, at=NOW)

    reopened = WorkCache(tmp_path / "works.json")

    assert reopened.facts(GHIBLI_CREDIT, NAUSICAA) == facts
    assert reopened.facts(GHIBLI_CREDIT, "Kiki’s Delivery Service") is None


def test_what_was_learned_is_laid_over_the_tracklist(tmp_path: Path) -> None:
    cache = WorkCache(tmp_path / "works.json")
    facts = WorkFacts(unambiguous=True, names=(WorkName("風の谷のナウシカ", True),))
    cache.record(GHIBLI_CREDIT, NAUSICAA, facts, at=NOW)

    [overlaid] = cache.overlay([GHIBLI])

    assert overlaid.tracks[0].work == facts
    assert overlaid.tracks[1].work is None
    assert GHIBLI.tracks[0].work is None


def test_a_title_nothing_is_filed_under_is_not_asked_again_within_the_ttl(
    tmp_path: Path,
) -> None:
    cache = WorkCache(tmp_path / "works.json")
    cache.record(GHIBLI_CREDIT, NAUSICAA, None, at=NOW)

    pending = cache.unlearned(
        [GHIBLI], now=NOW + timedelta(days=1), ttl=timedelta(days=30)
    )

    assert pending == [(GHIBLI_CREDIT, "Kiki’s Delivery Service")]


def test_what_was_learned_is_asked_again_once_the_ttl_passes(tmp_path: Path) -> None:
    cache = WorkCache(tmp_path / "works.json")
    cache.record(GHIBLI_CREDIT, NAUSICAA, WorkFacts(), at=NOW)
    cache.record(GHIBLI_CREDIT, "Kiki’s Delivery Service", None, at=NOW)

    pending = cache.unlearned(
        [GHIBLI], now=NOW + timedelta(days=31), ttl=timedelta(days=30)
    )

    assert pending == [
        (GHIBLI_CREDIT, NAUSICAA),
        (GHIBLI_CREDIT, "Kiki’s Delivery Service"),
    ]


def test_a_title_on_two_releases_is_asked_about_once() -> None:
    twice = Release(
        discogs_id=2,
        title="Again",
        artist=GHIBLI_CREDIT,
        tracks=(Track("A1", NAUSICAA, None),),
    )
    cache = WorkCache(Path("/nonexistent/never-written.json"))

    pending = cache.unlearned([GHIBLI, twice], now=NOW, ttl=timedelta(days=30))

    assert [title for _, title in pending] == [NAUSICAA, "Kiki’s Delivery Service"]


async def test_a_pass_learns_every_title_the_cache_lacks(tmp_path: Path) -> None:
    lookup = _lookup(nausicaa=WorkSearch((SUITE, OPENING), complete=True))
    cache = WorkCache(tmp_path / "works.json")
    learning = WorkLearning(
        cache, lookup, ttl=timedelta(days=30), wall_clock=lambda: NOW
    )

    learned = await learning.learn([GHIBLI])

    assert learned.count == 3
    assert lookup.asked == [NAUSICAA, "風の谷のナウシカ", "Kiki’s Delivery Service"]
    assert cache.durations(GHIBLI.discogs_id) is None
    assert cache.durations_learned_at(GHIBLI.discogs_id) == NOW
    assert cache.facts(GHIBLI_CREDIT, NAUSICAA) == WorkFacts(
        unambiguous=True, names=(WorkName("風の谷のナウシカ", unambiguous=False),)
    )
    assert cache.learned_at(GHIBLI_CREDIT, "Kiki’s Delivery Service") == NOW
    assert cache.overlay([GHIBLI])[0].tracks[0].work is not None


NOW = datetime(2026, 9, 13, tzinfo=UTC)

HISAISHI = WorkCredit(name="久石譲")
HOSONO = WorkCredit(name="細野晴臣")

SUITE = Work(
    names=("風の谷のナウシカ", "Nausicaä of the Valley of the Wind"),
    credits=(HISAISHI,),
)
OPENING = Work(
    names=(
        "風の谷のナウシカ（オープニング）",
        "Nausicaa of the Valley of the Wind (Opening)",
    ),
    credits=(HISAISHI,),
)


async def test_a_title_that_fails_on_its_own_is_skipped_and_the_pass_goes_on(
    tmp_path: Path,
) -> None:
    lookup = FakeWorkSource(
        {"Kiki’s Delivery Service": WorkSearch((), complete=True)},
        {"Joe Hisaishi": (("久石譲", "Joe Hisaishi"),)},
        fail_on=NAUSICAA,
    )
    cache = WorkCache(tmp_path / "works.json")
    cache.record_durations(GHIBLI.discogs_id, None, at=NOW)
    learning = WorkLearning(
        cache, lookup, ttl=timedelta(days=30), wall_clock=lambda: NOW
    )

    learned = await learning.learn([GHIBLI])

    assert (learned.count, learned.stopped) == (1, False)
    assert cache.learned_at(GHIBLI_CREDIT, NAUSICAA) is None
    assert cache.learned_at(GHIBLI_CREDIT, "Kiki’s Delivery Service") == NOW


async def test_the_source_refusing_stops_the_pass_and_keeps_what_it_learned(
    tmp_path: Path,
) -> None:
    lookup = FakeWorkSource(
        {NAUSICAA: WorkSearch((SUITE,), complete=True)},
        {"Joe Hisaishi": (("久石譲", "Joe Hisaishi"),)},
        fail_on="Kiki’s Delivery Service",
        failure=WorkSourceUnavailable("refused"),
    )
    cache = WorkCache(tmp_path / "works.json")
    learning = WorkLearning(
        cache, lookup, ttl=timedelta(days=30), wall_clock=lambda: NOW
    )

    learned = await learning.learn([GHIBLI])

    assert (learned.count, learned.stopped) == (1, True)
    assert cache.facts(GHIBLI_CREDIT, NAUSICAA) is not None
    assert cache.learned_at(GHIBLI_CREDIT, "Kiki’s Delivery Service") is None


async def test_a_pass_with_nothing_to_learn_asks_nothing(tmp_path: Path) -> None:
    cache = WorkCache(tmp_path / "works.json")
    cache.record(GHIBLI_CREDIT, NAUSICAA, None, at=NOW)
    cache.record(GHIBLI_CREDIT, "Kiki’s Delivery Service", None, at=NOW)
    cache.record_durations(GHIBLI.discogs_id, None, at=NOW)
    lookup = _lookup()
    learning = WorkLearning(
        cache, lookup, ttl=timedelta(days=30), wall_clock=lambda: NOW
    )

    assert await learning.learn([GHIBLI]) == Learned()
    assert lookup.asked == []


async def test_a_pressing_listing_the_same_tracks_lends_its_durations() -> None:
    lookup = _release_lookup(VINYL, v=SAME)

    lent = await durations_of(GHIBLI, lookup)

    assert lent == LentDurations(by_position={"A1": 600_000}, formats=('12" Vinyl',))
    assert lookup.releases_asked == [("A Symphonic Celebration", "Joe Hisaishi")]


async def test_vinyl_is_asked_for_before_any_other_medium() -> None:
    lookup = _release_lookup(CD, VINYL, c=SAME, v=SAME)

    lent = await durations_of(GHIBLI, lookup)

    assert isinstance(lent, LentDurations)
    assert lookup.tracks_asked == ["v"]


async def test_a_pressing_with_another_track_count_is_never_asked_for() -> None:
    lookup = _release_lookup(DIGITAL)

    assert await durations_of(GHIBLI, lookup) == "no_release"
    assert lookup.tracks_asked == []


IMAGE_SONG = Work(names=("風の谷のナウシカ",), credits=(HOSONO,))
NAUSICAA = "Nausicaä Of The Valley Of The Wind"

GHIBLI_CREDIT = "Joe Hisaishi, Royal Philharmonic Orchestra"
GHIBLI = Release(
    discogs_id=35860810,
    title="A Symphonic Celebration",
    artist=GHIBLI_CREDIT,
    tracks=(Track("A1", NAUSICAA, None), Track("A2", "Kiki’s Delivery Service", None)),
)

VINYL = FiledRelease("v", ('12" Vinyl',), track_count=2)
CD = FiledRelease("c", ("CD",), track_count=2)
DIGITAL = FiledRelease("d", ("Digital Media",), 29)


async def test_a_pressing_listing_other_tracks_lends_nothing() -> None:
    lookup = _release_lookup(CD, c=OTHER)

    assert await durations_of(GHIBLI, lookup) == "tracklist_differs"


async def test_no_more_than_a_few_pressings_are_asked_for() -> None:
    filed_releases = tuple(FiledRelease(str(n), ("CD",), 2) for n in range(5))
    lookup = _release_lookup(*filed_releases, **{str(n): OTHER for n in range(5)})

    await durations_of(GHIBLI, lookup)

    assert len(lookup.tracks_asked) == 3


SAME = (
    FiledTrack("Nausicaä of the Valley of the Wind", 600_000),
    FiledTrack("Kiki's Delivery Service", None),
)
OTHER = (FiledTrack("Princess Mononoke", 400_000), FiledTrack("Ponyo", 300_000))


def test_learned_durations_fill_blank_durations_and_never_a_listed_one(
    tmp_path: Path,
) -> None:
    cache = WorkCache(tmp_path / "works.json")
    cache.record_durations(GHIBLI.discogs_id, {"A1": 600_000, "A2": 200_000}, at=NOW)
    listed = replace_track_duration(GHIBLI, "A2", 210_000)

    [overlaid] = cache.overlay([listed])

    assert [track.duration_ms for track in overlaid.tracks] == [600_000, 210_000]
    assert [track.duration_learned for track in overlaid.tracks] == [True, False]


def test_only_a_release_with_a_blank_duration_has_durations_to_learn(
    tmp_path: Path,
) -> None:
    cache = WorkCache(tmp_path / "works.json")
    timed = replace_track_duration(replace_track_duration(GHIBLI, "A1", 1), "A2", 2)

    assert cache.unlearned_durations(
        [GHIBLI, timed], now=NOW, ttl=timedelta(days=30)
    ) == [GHIBLI]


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


def test_learned_durations_are_kept_for_the_next_process(tmp_path: Path) -> None:
    WorkCache(tmp_path / "works.json").record_durations(1, {"A1": 5}, at=NOW)

    reopened = WorkCache(tmp_path / "works.json")

    assert reopened.durations(1) == {"A1": 5}
    assert reopened.durations_learned_at(1) == NOW


async def test_a_pass_learns_the_durations_of_a_release_listing_none(
    tmp_path: Path,
) -> None:
    lookup = FakeWorkSource({}, {}, releases=(VINYL,), tracks={"v": SAME})
    cache = WorkCache(tmp_path / "works.json")
    cache.record(GHIBLI_CREDIT, NAUSICAA, None, at=NOW)
    cache.record(GHIBLI_CREDIT, "Kiki’s Delivery Service", None, at=NOW)
    learning = WorkLearning(
        cache, lookup, ttl=timedelta(days=30), wall_clock=lambda: NOW
    )

    learned = await learning.learn([GHIBLI])

    assert learned.count == 1
    assert cache.durations(GHIBLI.discogs_id) == {"A1": 600_000}
    assert cache.overlay([GHIBLI])[0].tracks[0].duration_ms == 600_000


class FakeWorkSource(WorkSource):
    def __init__(
        self,
        works: dict[str, WorkSearch],
        artists: dict[str, tuple[tuple[str, ...], ...]],
        *,
        fail_on: str | None = None,
        failure: Exception | None = None,
        releases: tuple[FiledRelease, ...] = (),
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
        self.releases_asked: list[tuple[str, str | None]] = []
        self.tracks_asked: list[str] = []

    async def releases_titled(
        self, title: str, artist: str | None
    ) -> tuple[FiledRelease, ...]:
        self.releases_asked.append((title, artist))
        return self._releases

    async def release_tracks(self, release_id: str) -> tuple[FiledTrack, ...]:
        self.tracks_asked.append(release_id)
        return self._tracks[release_id]

    async def works_named(self, title: str) -> WorkSearch:
        self.asked.append(title)
        if title == self._fail_on:
            raise self._failure
        return self._works.get(title, WorkSearch(works=(), complete=True))

    async def artists_named(self, name: str) -> tuple[tuple[str, ...], ...]:
        self.artists_asked.append(name)
        return self._artists.get(name, ())


def _lookup(**works: WorkSearch) -> FakeWorkSource:
    return FakeWorkSource(
        {
            NAUSICAA: works.get("nausicaa", WorkSearch((), True)),
            "風の谷のナウシカ": works.get(
                "japanese", WorkSearch((SUITE, IMAGE_SONG), complete=True)
            ),
        },
        {"Joe Hisaishi": (("久石譲", "Joe Hisaishi"),)},
    )


async def test_a_sides_last_track_is_never_lent_a_duration() -> None:
    both = (
        FiledTrack("Nausicaä of the Valley of the Wind", 600_000),
        FiledTrack("Kiki's Delivery Service", 540_000),
    )
    lookup = _release_lookup(VINYL, v=both)

    lent = await durations_of(GHIBLI, lookup)

    assert isinstance(lent, LentDurations)
    assert lent.by_position == {"A1": 600_000}


def _release_lookup(
    *filed_releases: FiledRelease, **tracks: tuple[FiledTrack, ...]
) -> FakeWorkSource:
    return FakeWorkSource({}, {}, releases=filed_releases, tracks=tracks)


async def test_learning_again_goes_on_from_where_the_source_stopped_it(
    tmp_path: Path,
) -> None:
    wall_clock = iter(NOW + timedelta(minutes=n) for n in range(100))
    cache = WorkCache(tmp_path / "works.json")
    an_hour_before = NOW - timedelta(hours=1)
    cache.record(GHIBLI_CREDIT, NAUSICAA, None, at=an_hour_before)
    cache.record(GHIBLI_CREDIT, "Kiki’s Delivery Service", None, at=an_hour_before)
    cache.record_durations(GHIBLI.discogs_id, None, at=an_hour_before)
    lookup = FakeWorkSource(
        {}, {}, fail_on="Kiki’s Delivery Service", failure=WorkSourceUnavailable("no")
    )
    learning = WorkLearning(
        cache, lookup, ttl=timedelta(days=30), wall_clock=lambda: next(wall_clock)
    )

    stopped = await learning.learn([GHIBLI], again=True)
    lookup.asked.clear()
    await learning.learn([GHIBLI])

    assert stopped.stopped
    assert NAUSICAA not in lookup.asked
    assert "Kiki’s Delivery Service" in lookup.asked
