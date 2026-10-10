import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from now_spinning import facts, journal
from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.geocode import Geocoder
from now_spinning.collection.places import Place, PlaceCache, Unplaced
from now_spinning.collection.release import Company
from now_spinning.collection.source import ContactSource
from now_spinning.history import History
from now_spinning.notify.fact_finder import CollectionFactFinder, PlaceLocator
from tests.facts.releases import release


async def test_a_side_ending_is_answered_with_a_fact_about_the_record() -> None:
    fact_finder = CollectionFactFinder(InMemoryCollection([HERE, OTHER]))

    fact = await fact_finder.find(
        HERE.discogs_id, "A", AT, history=History(), side_started_at=AT
    )

    assert fact is not None
    assert fact.text == "Side B holds the longest track on the album, at 17:29"


async def test_a_fact_names_the_shape_and_group_that_made_it() -> None:
    fact_finder = CollectionFactFinder(InMemoryCollection([HERE, OTHER]))

    fact = await fact_finder.find(
        HERE.discogs_id, "A", AT, history=History(), side_started_at=AT
    )

    assert fact is not None
    assert (fact.shape, fact.group) == ("long_track_ahead", "ahead")


async def test_the_journal_says_what_the_fact_that_was_told_beat(
    journal_file: Path,
) -> None:
    fact_finder = CollectionFactFinder(InMemoryCollection([HERE, OTHER]))

    await fact_finder.find(
        HERE.discogs_id, "A", AT, history=History(), side_started_at=AT
    )

    journal.close()
    told_entry = next(
        json.loads(line)
        for line in journal_file.read_text().splitlines()
        if json.loads(line)["kind"] == "facts.told"
    )
    assert told_entry["shape"] == "long_track_ahead"
    assert told_entry["passed_over"] and all(
        set(shape) == {"shape", "group"} and shape["shape"] != told_entry["shape"]
        for shape in told_entry["passed_over"]
    )


async def test_a_record_the_collection_no_longer_holds_is_answered_with_nothing() -> (
    None
):
    fact_finder = CollectionFactFinder(InMemoryCollection([OTHER]))

    assert (
        await fact_finder.find(
            HERE.discogs_id, "A", AT, history=History(), side_started_at=AT
        )
        is None
    )


HERE = release(1, tracks=[("A1", "Opener", 300), ("B1", "Sister Ray", 1049)])
OTHER = release(2, artist="Ellington", tracks=[("A1", "Caravan Nights", 320)])


async def test_a_side_ending_no_shape_can_speak_about_is_answered_with_nothing() -> (
    None
):
    quiet_release = release(3, tracks=[("A1", "Opener", 300)])
    fact_finder = CollectionFactFinder(InMemoryCollection([quiet_release]))

    assert (
        await fact_finder.find(
            quiet_release.discogs_id, "A", AT, history=History(), side_started_at=AT
        )
        is None
    )


async def test_the_journal_says_why_a_side_ending_got_nothing(
    journal_file: Path,
) -> None:
    quiet_release = release(3, tracks=[("A1", "Opener", 300)])
    fact_finder = CollectionFactFinder(InMemoryCollection([quiet_release]))

    await fact_finder.find(
        HERE.discogs_id, "A", AT, history=History(), side_started_at=AT
    )
    await fact_finder.find(
        quiet_release.discogs_id, "A", AT, history=History(), side_started_at=AT
    )

    journal.close()
    nothing_entries = [
        json.loads(line)
        for line in journal_file.read_text().splitlines()
        if json.loads(line)["kind"] == "facts.nothing"
    ]
    assert [entry["reason"] for entry in nothing_entries] == [
        "not_in_collection",
        "no_shape_fired",
    ]
    assert nothing_entries[1]["shapes"] == len(facts.CATALOG)


async def test_a_plant_is_looked_up_once_and_the_distance_named(
    tmp_path: Path,
) -> None:
    pressed_release = release(1, companies=[RECORD_INDUSTRY])
    contact_source = ScriptedContacts({11: "Haarlem"})
    fact_finder = CollectionFactFinder(
        InMemoryCollection([pressed_release]),
        locator=a_locator(tmp_path, contact_source),
    )

    first_fact = await fact_finder.find(
        pressed_release.discogs_id, "A", AT, history=History(), side_started_at=AT
    )
    await fact_finder.find(
        pressed_release.discogs_id, "A", AT, history=History(), side_started_at=AT
    )

    assert first_fact is not None
    assert first_fact.text == "Pressed at Record Industry, 11 miles from here"
    assert contact_source.asked == [11]
    assert PlaceCache.read(tmp_path / "places.json").get(11) == HAARLEM


async def test_a_plant_nothing_could_place_is_remembered_as_unplaceable(
    tmp_path: Path,
) -> None:
    pressed_release = release(1, companies=[RECORD_INDUSTRY])
    contact_source = ScriptedContacts({})
    fact_finder = CollectionFactFinder(
        InMemoryCollection([pressed_release]),
        locator=a_locator(tmp_path, contact_source),
    )

    await fact_finder.find(
        pressed_release.discogs_id, "A", AT, history=History(), side_started_at=AT
    )
    await fact_finder.find(
        pressed_release.discogs_id, "A", AT, history=History(), side_started_at=AT
    )

    assert contact_source.asked == [11]
    assert PlaceCache.read(tmp_path / "places.json").get(11) is Unplaced.UNPLACEABLE


async def test_a_plant_lookup_that_fails_still_leaves_the_plant_named(
    tmp_path: Path,
) -> None:
    pressed_release = release(1, companies=[RECORD_INDUSTRY])
    contact_source = BrokenContacts()
    fact_finder = CollectionFactFinder(
        InMemoryCollection([pressed_release]),
        locator=a_locator(tmp_path, contact_source),
    )

    fact = await fact_finder.find(
        pressed_release.discogs_id, "A", AT, history=History(), side_started_at=AT
    )

    assert fact is not None
    assert fact.text == "Pressed at Record Industry"


async def test_a_plant_whose_lookup_failed_is_asked_about_again(
    tmp_path: Path,
) -> None:
    pressed_release = release(1, companies=[RECORD_INDUSTRY])
    contact_source = BrokenContacts()
    fact_finder = CollectionFactFinder(
        InMemoryCollection([pressed_release]),
        locator=a_locator(tmp_path, contact_source),
    )

    await fact_finder.find(
        pressed_release.discogs_id, "A", AT, history=History(), side_started_at=AT
    )
    await fact_finder.find(
        pressed_release.discogs_id, "A", AT, history=History(), side_started_at=AT
    )

    assert contact_source.asked == [11, 11]
    assert PlaceCache.read(tmp_path / "places.json").get(11) is Unplaced.UNASKED


class BrokenContacts(ContactSource):
    def __init__(self) -> None:
        self.asked: list[int] = []

    async def contact(self, company_id: int) -> str | None:
        self.asked.append(company_id)
        raise RuntimeError("Discogs is down")


async def test_a_company_credited_under_two_roles_is_looked_up_once(
    tmp_path: Path,
) -> None:
    both_roles = release(
        1,
        companies=[
            RECORD_INDUSTRY,
            Company(discogs_id=11, name="Record Industry", role="Recorded At"),
        ],
    )
    contact_source = ScriptedContacts({11: "Haarlem"})
    fact_finder = CollectionFactFinder(
        InMemoryCollection([both_roles]), locator=a_locator(tmp_path, contact_source)
    )

    await fact_finder.find(
        both_roles.discogs_id, "A", AT, history=History(), side_started_at=AT
    )

    assert contact_source.asked == [11]


async def test_the_places_looked_up_before_the_deadline_are_kept(
    tmp_path: Path,
) -> None:
    two_plant_release = release(
        1,
        companies=[
            RECORD_INDUSTRY,
            Company(discogs_id=12, name="Slow Plant", role="Pressed By"),
        ],
    )
    place_cache_path = tmp_path / "places.json"
    fact_finder = CollectionFactFinder(
        InMemoryCollection([two_plant_release]),
        locator=PlaceLocator(
            AMSTERDAM,
            PlaceCache(place_cache_path),
            contact_source=HangingContacts({11: "Haarlem"}),
            geocoder=ScriptedGeocoder({"Haarlem": HAARLEM}),
            deadline_s=0.01,
        ),
    )

    await fact_finder.find(
        two_plant_release.discogs_id, "A", AT, history=History(), side_started_at=AT
    )

    place_cache = PlaceCache.read(place_cache_path)
    assert place_cache.get(11) == HAARLEM
    assert place_cache.get(12) is Unplaced.UNASKED


class HangingContacts(ContactSource):
    """Answers the companies it has a contact for, and hangs on the rest."""

    def __init__(self, contacts_by_company_id: dict[int, str]) -> None:
        self.contacts_by_company_id = contacts_by_company_id

    async def contact(self, company_id: int) -> str | None:
        if company_id not in self.contacts_by_company_id:
            await asyncio.Event().wait()
        return self.contacts_by_company_id[company_id]


AT = datetime(2026, 8, 8, 21, 30, tzinfo=UTC)
HAARLEM = Place(latitude=52.3874, longitude=4.6462)
AMSTERDAM = Place(latitude=52.3676, longitude=4.9041)
RECORD_INDUSTRY = Company(discogs_id=11, name="Record Industry", role="Pressed By")


class ScriptedContacts(ContactSource):
    def __init__(self, contacts_by_company_id: dict[int, str]) -> None:
        self.contacts_by_company_id = contacts_by_company_id
        self.asked: list[int] = []

    async def contact(self, company_id: int) -> str | None:
        self.asked.append(company_id)
        return self.contacts_by_company_id.get(company_id)


def a_locator(tmp_path: Path, contact_source: ContactSource) -> PlaceLocator:
    return PlaceLocator(
        AMSTERDAM,
        PlaceCache(tmp_path / "places.json"),
        contact_source=contact_source,
        geocoder=ScriptedGeocoder({"Haarlem": HAARLEM}),
    )


class ScriptedGeocoder(Geocoder):
    def __init__(self, places_by_contact: dict[str, Place]) -> None:
        self.places_by_contact = places_by_contact

    async def geocode(self, contact: str) -> Place | None:
        return self.places_by_contact.get(contact)
