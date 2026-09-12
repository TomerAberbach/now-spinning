"""Now-playing display on a Waveshare e-ink panel.

An :class:`~now_spinning.notify.sinks.EventSink` that draws every state
change to an e-paper HAT in a record-sleeve style: the track, album, artist,
side/position, the next track, and a progress bar when the duration is known;
a status screen with an icon for every other state.

The panel is optional. Its driver (``waveshare-epaper``) and Pillow are
imported lazily, and a missing driver or a panel that fails to initialize
disables the display instead of crashing the process.

The work is split by concern: :mod:`.screen` parses an event into the screen it
puts on the panel, :mod:`.typeset` measures and fits text to the panel,
:mod:`.playing` and :mod:`.status` compose the two kinds of screen,
:mod:`.render` turns a screen into a frame, :mod:`.schedule` decides when and
how the panel is refreshed, :mod:`.sink` runs the worker that carries those
decisions out, and :mod:`.display` drives the hardware.
"""

from .sink import EinkSink

# The sink, and nothing else. Everything a panel is made of is a module in
# here, and re-exporting it invites a caller to reach past the one thing this
# package is: an event sink someone put a display behind.
__all__ = ["EinkSink"]
