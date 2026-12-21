from pathlib import Path

from now_spinning import journal
from now_spinning.analyze.held_identification import HeldIdentification
from now_spinning.analyze.identify_scheduler import Identified
from now_spinning.analyze.resolve import Resolution
from now_spinning.collection.release import TrackRef
from now_spinning.generation import SessionGeneration
from now_spinning.identify.identification import Identification
from now_spinning.journal.reader import of_kind
from tests.fakes import FakeCollection


async def test_an_answer_no_fetch_will_settle_is_not_journaled_as_awaiting_one(
    journal_file: Path,
) -> None:
    held_identification = HeldIdentification(
        _AcceptsOneRequest(None),
        resolve=_resolve_nothing,
        session_generation=SessionGeneration(),
    )

    held_identification.hold(
        _answer("You And I"), preferred_track_ref=None, low_confidence=False
    )
    held_identification.hold(
        _answer("Halfway Sober"), preferred_track_ref=None, low_confidence=False
    )

    journal.close()
    awaiting = of_kind(journal_file, "collection.awaiting_new")
    assert [entry["title"] for entry in awaiting] == ["You And I"]


class _AcceptsOneRequest(FakeCollection):
    def request_additions(self) -> int | None:
        accepted = super().request_additions()
        return accepted if self.requests == 1 else None


async def _resolve_nothing(
    _identifications: object, _preferred_track_ref: TrackRef | None
) -> Resolution | None:
    return None


def _answer(title: str) -> Identified:
    identification = Identification(
        title=title,
        artist="Anarbor",
        release_title=None,
        fingerprint_id="x",
        duration_ms=None,
        play_offset_ms=0,
        confidence=100,
    )
    return Identified(
        identification=identification,
        readings=None,
        identifications=(identification,),
        captured_at=0.0,
        clip_s=12.0,
    )
