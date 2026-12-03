<h1 align="center">
  Now Spinning
</h1>

<div align="center">
  <a href="https://pypi.org/project/now-spinning">
    <img src="https://badgen.net/pypi/v/now-spinning" alt="version" />
  </a>
  <a href="https://github.com/TomerAberbach/now-spinning/actions/workflows/ci.yml">
    <img src="https://github.com/TomerAberbach/now-spinning/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI" />
  </a>
  <a href="https://github.com/sponsors/TomerAberbach">
    <img src="https://img.shields.io/static/v1?label=Sponsor&message=%E2%9D%A4&logo=GitHub&color=%23fe8e86" alt="Sponsor" />
  </a>
</div>

<div align="center">
  Your turntable, but it knows what it's spinning.
</div>

## Features

Now Spinning runs on a Raspberry Pi connected to your turntable. It listens to
the record playing and finds it in your [Discogs](https://www.discogs.com/)
collection, down to the side and track. Then it can:

- Show what is playing on an e-ink panel, and your listening stats between
  records
- Serve a web app to phones on your network
- Keep a history of everything you listen to
- Tell you a fact about the record when a side ends
- Suggest what to put on next
- Send what is playing to a webhook

## Docs

- [Setup](https://github.com/TomerAberbach/now-spinning/blob/main/docs/setup.md):
  what you need, and how to install it
- [Usage](https://github.com/TomerAberbach/now-spinning/blob/main/docs/usage.md):
  the commands, the panel, the web app, and troubleshooting
- [Using the data](https://github.com/TomerAberbach/now-spinning/blob/main/docs/data.md):
  the webhook and history formats, for your own code
- [How it works](https://github.com/TomerAberbach/now-spinning/blob/main/docs/how-it-works.md):
  a short overview for the curious

## Contributing

Stars are always welcome!

For bugs and feature requests,
[create an issue](https://github.com/TomerAberbach/now-spinning/issues/new).

With [`uv`](https://docs.astral.sh/uv/) installed, run these from a checkout:

```bash
scripts/check         # the checks CI runs, but for the frontend's
scripts/deploy-to-pi  # run your changes on your Pi. Also needs Node and pnpm
```

The first deploy copies the checkout to your Pi, then reports that the service
isn't running from it. Run `~/now-spinning-src/scripts/pi-setup` on the Pi to
switch it over, then deploy again.

## License

[MIT](https://github.com/TomerAberbach/now-spinning/blob/main/license) ©
[Tomer Aberbach](https://github.com/TomerAberbach)
