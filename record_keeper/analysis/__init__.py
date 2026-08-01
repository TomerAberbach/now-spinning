"""Audio in, conclusions about the record out.

Three layers, each composed over the one below. ``audio`` measures the signal
and says what it sounds like; ``turntable`` reads that as playback states;
``album`` reads those as what is on the turntable. Each layer drives the one
beneath it and reads only its neighbour's public API.

The rest of the modules here belong to that top layer, which is the one with
enough to decide to need help holding it: ``tracker`` (the local playhead),
``acceptance`` (whether an identification stands), ``spans`` (a track being
timed), ``rematch`` (an identification waiting on the collection) and
``reporting`` (what the sinks have been told). ``album`` composes them and
keeps the deciding.

What a sink finally receives is :mod:`record_keeper.playback`, which sits
above this package because ``notify`` speaks it too.
"""
