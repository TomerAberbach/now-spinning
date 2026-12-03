# The journal

- Write an entry's message as one line:
  `Statement[; consequence] [(key=value, key=value)]`. Use sentence case with no
  trailing period, and put numbers, thresholds, and flags in the trailing group
  under snake case keys. Write a release as `Artist — "Title"` and a track as
  `A1 "Title"`, levels in `dBFS`, and durations in `s` or `ms`
- Keep `hold`, `commit`, `rotate`, and `rename` out of the functions the package
  exports. Only `segments.py` decides which file an entry goes to
- Use `journal.write_once` for an entry written once per journal file, because
  only the journal tracks when a new file begins
