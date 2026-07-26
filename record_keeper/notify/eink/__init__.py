"""Now-playing display on a Waveshare e-ink panel.

An :class:`~record_keeper.notify.events.EventSink` that draws every state
change to an e-paper HAT in a record-sleeve style: the track, album, artist,
side/position, the next track, and a progress bar when the duration is known;
a status screen with an icon for every other state.

The panel is optional. Its driver (``waveshare_epd``) and Pillow are imported
lazily, and a missing driver or a panel that fails to initialize disables the
display instead of crashing the run.

The work is split by concern: :mod:`.screen` parses an event into the screen it
puts on the panel, :mod:`.typeset` measures and fits text to the panel,
:mod:`.playing` and :mod:`.status` compose the two kinds of screen,
:mod:`.render` turns a screen into a frame, :mod:`.sink` decides when and how
the panel is refreshed, and :mod:`.display` drives the hardware.
"""

from .display import Display, WaveshareDisplay
from .render import Frame, Renderer
from .screen import Blank, Card, Held, Screen, Status, screen_for
from .sink import EinkSink

__all__ = [
    "Blank",
    "Card",
    "Display",
    "EinkSink",
    "Frame",
    "Held",
    "Renderer",
    "Screen",
    "Status",
    "WaveshareDisplay",
    "screen_for",
]
