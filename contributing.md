# Contributing

You need [`uv`](https://docs.astral.sh/uv/). The web app also needs
[Node.js](https://nodejs.org) and [pnpm](https://pnpm.io). Run everything from
the root of a checkout.

## Checks

```bash
scripts/check      # the checks CI runs, except the web app's
scripts/web/check  # the web app's checks
```

Run one test file with `scripts/test tests/analyze/test_turntable.py`. It finds
a library that the panel's image tests need, so use it instead of `pytest`.

## Trying a change

Without a Pi, run over a recording of a turntable:

```bash
uv run now-spinning --replay side-a.wav -v
```

With a Pi that is already [set up](docs/setup.md), copy your checkout to it and
restart the service:

```bash
scripts/pi/deploy
```

The first deploy copies the checkout, then reports that the service isn't
running from it. Run `~/now-spinning-src/scripts/pi/setup` on the Pi to switch
it over, then deploy again.

The script connects to `pi@now-spinning.local`. Set `NOW_SPINNING_PI` to reach
another address.

## Releasing

A maintainer releases from a checkout that uses
[`jj`](https://github.com/jj-vcs/jj), with every change committed:

```bash
scripts/release minor  # or patch, or major
```

It raises the version, runs the checks, and shows the commits it will publish.
Once you confirm, it pushes `main` and a version tag, and GitHub publishes to
PyPI.

## Reporting a bug

[Create an issue](https://github.com/TomerAberbach/now-spinning/issues/new) and
attach the [journal](docs/usage.md#the-journal) of the record that went wrong.
