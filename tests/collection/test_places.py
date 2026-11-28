import asyncio
import json
from pathlib import Path

from now_spinning.collection.places import PlaceCache, PlaceLocator
from now_spinning.collection.release import Company
from now_spinning.collection.source import ContactSource
from now_spinning.journal.reader import of_kind
from now_spinning.place import Place
from now_spinning.progress import unreported
from tests import fakes


def test_a_place_looked_up_once_is_read_back_by_the_next_process(
    tmp_path: Path,
) -> None:
    path = tmp_path / "places.json"
    PlaceCache(path).remember({7: HAARLEM})

    assert PlaceCache(path).placed([7]) == {7: HAARLEM}


HAARLEM = Place(latitude=52.3874, longitude=4.6462)
NASHVILLE = Place(latitude=36.1627, longitude=-86.7816)


def test_a_company_that_could_not_be_placed_is_not_asked_about_again(
    tmp_path: Path,
) -> None:
    path = tmp_path / "places.json"
    PlaceCache(path).remember({7: None})

    place_cache = PlaceCache(path)
    assert place_cache.asked(7)
    assert place_cache.placed([7]) == {}


def test_a_company_nobody_has_looked_up_is_unasked(tmp_path: Path) -> None:
    assert not PlaceCache(tmp_path / "places.json").asked(7)


def test_the_cache_answers_the_places_of_the_companies_that_have_one(
    tmp_path: Path,
) -> None:
    place_cache = PlaceCache(tmp_path / "places.json")
    place_cache.remember({7: HAARLEM, 8: None})

    assert place_cache.placed([7, 8, 9]) == {7: HAARLEM}


def test_a_missing_cache_is_an_empty_one_rather_than_an_error(tmp_path: Path) -> None:
    assert not PlaceCache(tmp_path / "nothing.json").asked(7)


def test_an_unreadable_cache_is_an_empty_one_rather_than_an_error(
    tmp_path: Path,
) -> None:
    path = tmp_path / "places.json"
    path.write_text("{not json", encoding="utf-8")

    assert not PlaceCache(path).asked(7)


def test_an_entry_the_cache_cannot_read_is_skipped_and_the_rest_kept(
    tmp_path: Path,
) -> None:
    path = tmp_path / "places.json"
    path.write_text(json.dumps({"7": {"latitude": 1.0}, "8": None}), encoding="utf-8")

    place_cache = PlaceCache(path)
    assert not place_cache.asked(7)
    assert place_cache.asked(8)


def test_an_unwritable_cache_is_journaled_and_kept_in_memory(
    tmp_path: Path, journal_file: Path
) -> None:
    path = tmp_path / "places.json"
    path.mkdir()
    place_cache = PlaceCache(path)

    place_cache.remember({7: HAARLEM, 8: None})

    assert place_cache.placed([7]) == {7: HAARLEM}
    (unwritable,) = of_kind(journal_file, "cache.unwritable")
    assert unwritable["path"] == str(path)


async def test_each_place_is_written_down_as_soon_as_it_is_looked_up(
    tmp_path: Path,
) -> None:
    locator = PlaceLocator(
        PlaceCache(tmp_path / "places.json"),
        contact_source=_FirstThenHangs("Haarlem"),
        geocoder=fakes.ScriptedGeocoder({"Haarlem": HAARLEM}),
    )
    lookups = asyncio.create_task(
        locator.places(
            [
                Company(discogs_id=7, name="Haarlem Plant", role="Pressed By"),
                Company(discogs_id=8, name="Slow Plant", role="Pressed By"),
            ],
            bounded=False,
        )
    )
    try:
        async with asyncio.timeout(2):
            while not PlaceCache(tmp_path / "places.json").asked(7):
                await asyncio.sleep(0.01)
    finally:
        lookups.cancel()
        await asyncio.gather(lookups, return_exceptions=True)

    assert PlaceCache(tmp_path / "places.json").placed([7, 8]) == {7: HAARLEM}


class _FirstThenHangs(ContactSource):
    def __init__(self, contact: str) -> None:
        self._contact: str | None = contact

    async def contact(self, company_id: int) -> str | None:
        contact, self._contact = self._contact, None
        if contact is None:
            await asyncio.Event().wait()
        return contact


async def test_looking_up_again_fills_in_a_missing_place(tmp_path: Path) -> None:
    place_cache = PlaceCache(tmp_path / "places.json")
    place_cache.remember({7: None})
    locator = PlaceLocator(
        place_cache,
        contact_source=_SameContact("Haarlem"),
        geocoder=fakes.ScriptedGeocoder({"Haarlem": HAARLEM}),
    )
    reported: list[tuple[int, int | None]] = []

    error = await locator.look_up_again(
        [Company(discogs_id=7, name="Haarlem Plant", role="Pressed By")],
        lambda done, total: reported.append((done, total)),
    )

    assert error is None
    assert place_cache.placed([7]) == {7: HAARLEM}
    assert reported == [(1, 1)]


async def test_looking_up_again_keeps_a_place_where_none_is_found(
    tmp_path: Path,
) -> None:
    place_cache = PlaceCache(tmp_path / "places.json")
    place_cache.remember({8: NASHVILLE})
    locator = PlaceLocator(
        place_cache,
        contact_source=_SameContact("Nowhere"),
        geocoder=fakes.ScriptedGeocoder({}),
    )

    await locator.look_up_again(
        [Company(discogs_id=8, name="Nashville Plant", role="Pressed By")],
        unreported,
    )

    assert place_cache.placed([8]) == {8: NASHVILLE}


async def test_looking_up_again_ends_when_lookups_keep_failing(tmp_path: Path) -> None:
    contact_source = _Unreachable()
    locator = PlaceLocator(
        PlaceCache(tmp_path / "places.json"),
        contact_source=contact_source,
        geocoder=fakes.ScriptedGeocoder({}),
    )
    companies = [
        Company(discogs_id=n, name=f"Plant {n}", role="Pressed By") for n in range(9)
    ]

    error = await locator.look_up_again(companies, unreported)

    assert error == "OSError"
    assert contact_source.asked == 3


async def test_failing_lookups_end_with_the_companies_left_unasked(
    tmp_path: Path,
) -> None:
    contact_source = _Unreachable()
    place_cache = PlaceCache(tmp_path / "places.json")
    locator = PlaceLocator(
        place_cache,
        contact_source=contact_source,
        geocoder=fakes.ScriptedGeocoder({}),
    )
    companies = [
        Company(discogs_id=n, name=f"Plant {n}", role="Pressed By") for n in range(9)
    ]

    places = await locator.places(companies)

    assert places == {}
    assert contact_source.asked == 3
    assert not any(place_cache.asked(company.discogs_id) for company in companies)


async def test_a_lookup_that_succeeds_starts_the_count_of_failures_over(
    tmp_path: Path,
) -> None:
    contact_source = _FailsFor({1, 2, 4, 5})
    locator = PlaceLocator(
        PlaceCache(tmp_path / "places.json"),
        contact_source=contact_source,
        geocoder=fakes.ScriptedGeocoder({"Haarlem": HAARLEM}),
    )
    companies = [
        Company(discogs_id=n, name=f"Plant {n}", role="Pressed By") for n in range(1, 7)
    ]

    places = await locator.places(companies)

    assert places == {3: HAARLEM, 6: HAARLEM}


async def test_companies_that_keep_failing_leave_the_rest_to_be_looked_up(
    tmp_path: Path,
) -> None:
    locator = PlaceLocator(
        PlaceCache(tmp_path / "places.json"),
        contact_source=_FailsFor({1, 2, 3}),
        geocoder=fakes.ScriptedGeocoder({"Haarlem": HAARLEM}),
    )
    companies = [
        Company(discogs_id=n, name=f"Plant {n}", role="Pressed By") for n in range(1, 6)
    ]
    await locator.places(companies)

    places = await locator.places(companies)

    assert places == {4: HAARLEM, 5: HAARLEM}


async def test_the_next_call_looks_up_what_failing_lookups_left(
    tmp_path: Path,
) -> None:
    place_cache = PlaceCache(tmp_path / "places.json")
    geocoder = fakes.ScriptedGeocoder({"Haarlem": HAARLEM})
    companies = [
        Company(discogs_id=n, name=f"Plant {n}", role="Pressed By") for n in range(4)
    ]
    await PlaceLocator(
        place_cache, contact_source=_Unreachable(), geocoder=geocoder
    ).places(companies)

    places = await PlaceLocator(
        place_cache, contact_source=_SameContact("Haarlem"), geocoder=geocoder
    ).places(companies)

    assert places == dict.fromkeys(range(4), HAARLEM)


class _FailsFor(ContactSource):
    def __init__(self, company_ids: set[int]) -> None:
        self._company_ids = company_ids

    async def contact(self, company_id: int) -> str | None:
        if company_id in self._company_ids:
            raise OSError("unreachable")
        return "Haarlem"


class _Unreachable(ContactSource):
    def __init__(self) -> None:
        self.asked = 0

    async def contact(self, company_id: int) -> str | None:
        self.asked += 1
        raise OSError("unreachable")


class _SameContact(ContactSource):
    def __init__(self, contact: str) -> None:
        self._contact = contact

    async def contact(self, company_id: int) -> str | None:
        return self._contact
