from now_spinning.collection.release import Release
from now_spinning.collection.source import AsPublished, ReleaseSource


class FakeReleaseSource(ReleaseSource):
    def __init__(
        self,
        *,
        all_releases: list[Release] | Exception | None = None,
        additions: list[Release] | Exception | None = None,
    ):
        self._all = all_releases
        self._additions = additions
        self.asked_about: list[set[int]] = []

    async def fetch_all(self) -> AsPublished:
        return answer(self._all)

    async def fetch_added(self, known_ids: set[int]) -> AsPublished:
        self.asked_about.append(known_ids)
        return answer(self._additions)


def answer(answer: list[Release] | Exception | None) -> AsPublished:
    if isinstance(answer, Exception):
        raise answer
    return AsPublished(answer or ())
