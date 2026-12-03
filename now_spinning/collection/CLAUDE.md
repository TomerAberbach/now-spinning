# The collection

- Keep `discogs/` and `musicbrainz/` to one API each, and import no matching
  code there. The interfaces they implement are in `source.py` for that reason
- Keep the full fetch on its schedule however often additions are fetched. Only
  a full fetch picks up edits to a release
- Rebuild the overlaid releases only when `generation` moves, never on an
  observed duration
- Write the fetched releases to the cache, never the overlaid ones
