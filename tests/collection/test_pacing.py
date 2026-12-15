from pathlib import Path

import httpx2
import pytest

from now_spinning import journal
from now_spinning.collection.pacing import Pacer, RateLimit
from now_spinning.journal.reader import of_kind
from tests.collection.fakes import VirtualTime


@pytest.mark.parametrize("status", [408, 429, 500, 503])
async def test_a_request_that_failed_transiently_is_sent_again(status: int) -> None:
    service = _Service(httpx2.Response(status), httpx2.Response(200))

    response = await service.send()

    assert response.status_code == 200


async def test_an_unreachable_service_is_raised_without_waiting() -> None:
    service = _Service(httpx2.ConnectError("unreachable"), httpx2.Response(200))

    with pytest.raises(httpx2.ConnectError):
        await service.send()

    assert service.sent_at == [0.0]


async def test_a_request_refused_for_good_is_sent_once() -> None:
    service = _Service(httpx2.Response(404), httpx2.Response(200))

    response = await service.send()

    assert response.status_code == 404
    assert service.sent_at == [0.0]


async def test_each_wait_after_a_failure_doubles_the_last() -> None:
    service = _Service(*[httpx2.Response(500)] * 4)

    response = await service.send(max_waits=3, first_wait_s=5.0)

    assert response.status_code == 500
    assert service.sent_at == [0.0, 5.0, 15.0, 35.0]


@pytest.mark.parametrize(
    ("retry_after", "sent_again_at"),
    [("30", 30.0), ("0", 5.0)],
    ids=["longer-than-the-wait", "shorter-than-the-wait"],
)
async def test_a_retry_after_only_lengthens_the_wait(
    retry_after: str, sent_again_at: float
) -> None:
    refusal = httpx2.Response(503, headers={"Retry-After": retry_after})
    service = _Service(refusal, httpx2.Response(200))

    await service.send(first_wait_s=5.0)

    assert service.sent_at == [0.0, sent_again_at]


async def test_a_rate_limit_is_waited_out_for_its_whole_window() -> None:
    service = _Service(httpx2.Response(429), httpx2.Response(200))

    await service.send(first_wait_s=5.0, window_s=60.0)

    assert service.sent_at == [0.0, 60.0]


async def test_a_failure_waited_out_is_journaled(journal_file: Path) -> None:
    service = _Service(httpx2.Response(500), httpx2.Response(200))

    await service.send(first_wait_s=5.0)

    journal.close()
    [deferred] = of_kind(journal_file, "request.deferred")
    assert deferred["host"] == "service.test"
    assert deferred["status"] == 500
    assert deferred["wait_s"] == 5.0


class _Service:
    """Gives each answer in turn, recording when it was asked."""

    def __init__(self, *answers: httpx2.Response | httpx2.TransportError) -> None:
        self._answers = list(answers)
        self._virtual_time = VirtualTime()
        self.sent_at: list[float] = []

    async def send(
        self, *, max_waits: int = 4, first_wait_s: float = 5.0, window_s: float = 0.0
    ) -> httpx2.Response:
        pacer = Pacer(
            RateLimit(
                min_request_interval_s=0.0,
                max_waits=max_waits,
                first_wait_s=first_wait_s,
                window_s=window_s,
            ),
            clock=self._virtual_time.clock,
            sleep=self._virtual_time.sleep,
        )
        async with httpx2.AsyncClient(
            transport=httpx2.MockTransport(self._answer)
        ) as client:
            return await pacer.send(lambda: client.get("https://service.test/page"))

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        self.sent_at.append(self._virtual_time.now)
        answer = self._answers.pop(0)
        if isinstance(answer, httpx2.TransportError):
            raise answer
        return answer
