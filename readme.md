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

<br>

<div align="center">
  <img src="https://raw.githubusercontent.com/TomerAberbach/now-spinning/main/assets/panel-angle.jpg" alt="The e-ink panel in a wooden frame on a wall, below the sleeve of the record playing. It shows side A, track 1, That Old Feeling by Chet Baker, a progress bar, and the next track" width="410" />
  <img src="https://raw.githubusercontent.com/TomerAberbach/now-spinning/main/assets/panel-front.jpg" alt="The same panel from the front" width="410" />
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

<div align="center">
  <img src="https://raw.githubusercontent.com/TomerAberbach/now-spinning/main/examples/screens/09f__fact__with_suggestion.png" alt="The panel at the end of a record, with a fact about it and a record to play next" width="270" />
  <img src="https://raw.githubusercontent.com/TomerAberbach/now-spinning/main/examples/screens/40__genres.png" alt="The panel between records, with the genres listened to week by week" width="270" />
  <img src="https://raw.githubusercontent.com/TomerAberbach/now-spinning/main/examples/screens/36__clock.png" alt="The panel between records, with the hours of the day listened in" width="270" />
</div>

## What you need

- A Raspberry Pi running the 64-bit Raspberry Pi OS
- A USB audio interface, and a phono preamp unless your turntable or interface
  has one built in
- A [Discogs](https://www.discogs.com/) account with your records in its
  collection
- An [ACRCloud](https://www.acrcloud.com/) account to identify the music. It is
  free for a 14-day trial, then charges for each request
- A Waveshare e-ink panel (optional). The default is the 13.3" HAT (K)

## Install

On the Pi:

```bash
curl -LsSf https://raw.githubusercontent.com/TomerAberbach/now-spinning/main/scripts/pi/setup | bash
```

Then run `sudo reboot`, reconnect, and follow the
[setup guide](https://github.com/TomerAberbach/now-spinning/blob/main/docs/setup.md#3-get-the-keys)
to add your keys and start the service. The guide also covers flashing the SD
card and connecting the turntable.

## Privacy

Now Spinning has no server of its own. It sends short clips of what is playing
to ACRCloud, and looks up your records on Discogs, MusicBrainz, and
OpenStreetMap. See
[what leaves your network](https://github.com/TomerAberbach/now-spinning/blob/main/docs/how-it-works.md#what-leaves-your-network).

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

To change the code, see the
[contributing guide](https://github.com/TomerAberbach/now-spinning/blob/main/contributing.md).

## License

[MIT](https://github.com/TomerAberbach/now-spinning/blob/main/license) ©
[Tomer Aberbach](https://github.com/TomerAberbach)

The package also bundles fonts, icons, city data, and web libraries under their
own licenses. See
[credits](https://github.com/TomerAberbach/now-spinning/blob/main/docs/how-it-works.md#credits).

This application uses Discogs’ API but is not affiliated with, sponsored or
endorsed by Discogs. ‘Discogs’ is a trademark of Zink Media, LLC.
