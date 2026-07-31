"""The three analysis layers, each composed over the one below.

``audio`` measures the signal and says what it sounds like; ``turntable``
reads that as playback states; ``album`` reads those as what is on the
turntable. Each layer drives the one beneath it and reads only its
neighbour's public API.
"""
