"""Which of the identifier's candidates the shelf takes."""

from now_spinning.analyze.resolve import collection_resolver
from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.release import Release, Track
from now_spinning.config import Config
from now_spinning.identify.identification import Identification

MIN_MATCH_RATIO = Config().discogs.min_match_ratio


def _candidate(title: str, artist: str, confidence: float) -> Identification:
    return Identification(
        title=title,
        artist=artist,
        album=None,
        fingerprint_id="x",
        duration_ms=None,
        play_offset_ms=0,
        confidence=confidence,
    )


_LA_LA_LAND = Release(
    discogs_id=9713132,
    title="La La Land (Original Motion Picture Soundtrack)",
    artist="Justin Hurwitz",
    tracks=(
        Track("A1", "Another Day Of Sun", None),
        Track("A6", "City Of Stars", None),
    ),
)


async def test_a_lower_ranked_candidate_wins_when_it_is_the_record_owned() -> None:
    # A real response: a cue from a deluxe edition of the same score outranked
    # the pressing on the shelf by three points.
    resolve = collection_resolver(InMemoryCollection([_LA_LA_LAND]), MIN_MATCH_RATIO)

    resolution = await resolve(
        (
            _candidate("Credits", "Justin Hurwitz", 52),
            _candidate("Another Day Of Sun", "La La Land Cast", 49),
        ),
        None,
    )

    assert resolution is not None
    assert resolution.readings.likeliest.track.position == "A1"
    # The taken candidate's own timing, not the one ranked above it.
    assert resolution.identification.confidence == 49


async def test_candidates_matching_alike_are_separated_by_confidence() -> None:
    # Two pressings of one track: the identifier's score is what says which
    # edit is playing, and so where in the track the needle is.
    resolve = collection_resolver(InMemoryCollection([_LA_LA_LAND]), MIN_MATCH_RATIO)

    resolution = await resolve(
        (
            _candidate("Another Day Of Sun", "La La Land Cast", 46),
            _candidate("Another Day Of Sun", "La La Land Cast", 49),
        ),
        None,
    )

    assert resolution is not None
    assert resolution.identification.confidence == 49


async def test_candidates_matching_different_records_are_separated_by_credit() -> None:
    # A real session: the identifier's first candidate named a title exactly
    # as one record on the shelf lists it and its second as another does, at
    # equal confidence. Each matches its record perfectly, so the title says
    # nothing about which is on the platter, and the identifier's order
    # between them is not evidence either. The credit is.
    night_train = Release(
        discogs_id=5179490,
        title="Night Train",
        artist="The Oscar Peterson Trio",
        tracks=(Track("B4", "Band Call", None),),
    )
    ellington = Release(
        discogs_id=2226368,
        title="This Is Duke Ellington",
        artist="Duke Ellington",
        tracks=(Track("D2", "Caravan", None),),
    )
    resolve = collection_resolver(
        InMemoryCollection([ellington, night_train]), MIN_MATCH_RATIO
    )

    resolution = await resolve(
        (
            _candidate("Caravan", "The Oscar Peterson Trio", 100),
            _candidate("Band Call", "The Oscar Peterson Trio", 100),
        ),
        None,
    )

    assert resolution is not None
    assert resolution.readings.likeliest.release.discogs_id == 5179490
    assert resolution.identification.title == "Band Call"
