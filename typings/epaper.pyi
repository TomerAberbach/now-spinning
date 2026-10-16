"""The parts of ``waveshare-epaper`` this program uses.

It redistributes Waveshare's drivers under a package of its own and ships no
types. The panel is installed on Linux alone, so on any other machine the
import cannot be resolved. The panel module uses one call, which returns a driver
module. That module's own surface is checked nowhere, because it is a different
module per panel.
"""

from types import ModuleType

def epaper(model: str) -> ModuleType: ...
def modules() -> list[str]: ...
