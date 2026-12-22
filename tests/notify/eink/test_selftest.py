from typing import Literal

import pytest
from PIL.Image import Image

from now_spinning.config import EinkConfig
from now_spinning.notify.eink import selftest as selftest_module
from now_spinning.notify.eink.panel import Panel, RotatedPanel, Strip
from now_spinning.notify.eink.selftest import selftest
from now_spinning.panel_pattern import PanelPattern


@pytest.mark.parametrize(
    ("rotate", "refreshes", "reported"),
    [
        (0, ["full", "partial", "partial", "sleep"], "grew its bar twice"),
        (90, ["full", "full", "sleep"], "cannot grow without a full refresh"),
    ],
)
def test_the_bar_pattern_reports_whether_the_bar_grew_in_part(
    rotate: Literal[0, 90],
    refreshes: list[str],
    reported: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    panel = RefreshLog()

    def open_rotated(config: EinkConfig) -> Panel:
        return RotatedPanel(panel, config.rotate)

    monkeypatch.setattr(selftest_module, "open_panel", open_rotated)

    status = selftest(EinkConfig(rotate=rotate), PanelPattern.BAR)

    assert status == 0
    assert panel.refreshes == refreshes
    assert reported in capsys.readouterr().out


class RefreshLog(Panel):
    width = 960
    height = 680

    def __init__(self) -> None:
        self.refreshes: list[str] = []

    def paint_full(self, image: Image, *, grows: bool = False) -> None:
        self.refreshes.append("full")

    def paint_partial(self, image: Image, strip: Strip) -> bool:
        self.refreshes.append("partial")
        return True

    def sleep(self) -> None:
        self.refreshes.append("sleep")
