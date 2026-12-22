# Notifying

- To add a sink, implement `EventSink` and add it to `_sinks` in `__init__.py`
- After changing how `eink/panel.py` refreshes the panel, ask the user to run
  `now-spinning test-panel --bar` on the Pi, with the service stopped, and to
  send a photo. The goldens show the frame sent to the panel, not the black each
  waveform leaves on it
- Only `HistorySink` writes the history directory. Facts and suggestions read
  the history they are handed
