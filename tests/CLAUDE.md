# Tests

- Reach only what a caller outside the package may reach, because `basedpyright`
  rejects private names here too. Run the code through its public step, such as
  `Process.step`, and assert through the test double. To shorten a duration,
  make it a setting on the object rather than patching a constant
- Build an album session from the stubs in `fakes.py`
