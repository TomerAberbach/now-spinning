import pytest

from now_spinning.analyze.resolve import Resolver, resolver_over
from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.release import Release, Track
from now_spinning.config import Config
from now_spinning.identify.identification import Identification


async def test_a_lower_ranked_identification_wins_when_it_is_the_release_owned() -> (
    None
):
    resolve = _resolver_over(_LA_LA_LAND)

    resolution = await resolve(
        (
            _identification("Credits", "Justin Hurwitz", 52),
            _identification("Another Day Of Sun", "Justin Hurwitz", 49),
        ),
        None,
    )

    assert resolution is not None
    assert resolution.readings.likeliest.track.position == "A1"
    assert resolution.identification.confidence == 49


async def test_identifications_found_alike_are_separated_by_confidence() -> None:
    resolve = _resolver_over(_LA_LA_LAND)

    resolution = await resolve(
        (
            _identification("Another Day Of Sun", "La La Land Cast", 46),
            _identification("Another Day Of Sun", "La La Land Cast", 49),
        ),
        None,
    )

    assert resolution is not None
    assert resolution.identification.confidence == 49


async def test_identifications_of_different_releases_are_separated_by_credit() -> None:
    night_train_release = Release(
        discogs_id=5179490,
        title="Night Train",
        artist="The Oscar Peterson Trio",
        tracks=(Track("B4", "Band Call", None),),
    )
    ellington_release = Release(
        discogs_id=2226368,
        title="This Is Duke Ellington",
        artist="Duke Ellington",
        tracks=(Track("D2", "Caravan", None),),
    )
    resolve = _resolver_over(ellington_release, night_train_release)

    resolution = await resolve(
        (
            _identification("Caravan", "The Oscar Peterson Trio", 100),
            _identification("Band Call", "The Oscar Peterson Trio", 100),
        ),
        None,
    )

    assert resolution is not None
    assert resolution.readings.likeliest.release.discogs_id == 5179490
    assert resolution.identification.title == "Band Call"


@pytest.mark.parametrize(
    ("weak_title", "weak_artist", "title_owned"),
    [
        # Found by a qualifier alone, as "Death Of Moinee" is in a longer title
        ("Postlude (Death Of Moinee)", "Richard Mills", "Death Of Moinee"),
        # Found by its whole title, credited to somebody else
        ("Halfway", "Richard Mills", "Halfway"),
    ],
    ids=["derived-title", "wrong-credit"],
)
async def test_a_weak_reading_does_not_hide_a_confident_record_not_owned(
    weak_title: str, weak_artist: str, title_owned: str
) -> None:
    owned_release = Release(
        discogs_id=7,
        title="Owned",
        artist="The Oscar Peterson Trio",
        tracks=(Track("A1", title_owned, None),),
    )
    weak = _identification(weak_title, weak_artist, 28)
    resolve = _resolver_over(owned_release)
    assert await resolve((weak,), None) is not None

    resolution = await resolve(
        (_identification("Halfway Sober", "Anarbor", 97), weak), None
    )

    assert resolution is None


def _resolver_over(*releases: Release) -> Resolver:
    config = Config()
    return resolver_over(
        InMemoryCollection(releases),
        config.discogs.min_title_similarity,
        config.identify,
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


@pytest.mark.parametrize("medley_first", [True, False])
async def test_the_track_named_whole_outranks_a_medley_naming_it(
    medley_first: bool,
) -> None:
    resolve = _resolver_over(_LA_LA_LAND)
    medley = _identification(
        "City Of Stars / May Finally Come True", "Justin Hurwitz", 100
    )
    whole = _identification("City Of Stars", "Justin Hurwitz", 100)

    resolution = await resolve(
        (medley, whole) if medley_first else (whole, medley), None
    )

    assert resolution is not None
    assert resolution.identification is whole


def _identification(title: str, artist: str, confidence: float) -> Identification:
    return Identification(
        title=title,
        artist=artist,
        release_title=None,
        fingerprint_id="x",
        duration_ms=None,
        play_offset_ms=0,
        confidence=confidence,
    )
