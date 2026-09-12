from now_spinning.collection.release import Release
from now_spinning.collection.source import AsPublished, ReleaseSource


class FakeReleaseSource(ReleaseSource):
    def __init__(
        self,
        *,
        all_releases: list[Release] | Exception | None = None,
        additions: list[Release] | Exception | None = None,
    ):
        self._all_releases = all_releases
        self._additions = additions
        self.asked_about: list[set[int]] = []

    async def fetch_all(self) -> AsPublished:
        return answer(self._all_releases)

    async def fetch_added(self, known_ids: set[int]) -> AsPublished:
        self.asked_about.append(known_ids)
        return answer(self._additions)


def answer(releases_or_error: list[Release] | Exception | None) -> AsPublished:
    if isinstance(releases_or_error, Exception):
        raise releases_or_error
    return AsPublished(releases_or_error or ())
