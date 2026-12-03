# Notifying

- To add a sink, implement `EventSink` and add it to `_sinks` in `__init__.py`
- Only `HistorySink` writes the history directory. Facts and suggestions read
  the history they are handed
