# Web app

A web app for phones on the same network as the turntable. `[web] enabled` turns
it on, and it needs the `web` extra.

It runs as a process of its own, `now-spinning web`, beside the one that
listens. It reads the history, the collection and the caches from the config
directory and asks the listening process for the rest over its control socket. A
fault in it cannot disturb the listening or the panel.

## Who may use it

Anyone on the network, with no login. The checks keep out everything else:

| Check                                                                                                            | What it keeps out                                                                                                                         |
| ---------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| The client's address is a private, loopback or link-local one                                                    | A client on the internet, where a router forwards the port                                                                                |
| The request is addressed to this machine's name, one of its names in `[web] hosts`, `localhost` or an IP address | [DNS rebinding](https://en.wikipedia.org/wiki/DNS_rebinding), where a page elsewhere makes its own name resolve to this machine's address |
| A change is a `POST` from the app's own origin                                                                   | A page elsewhere that posts to this machine from a browser on the network                                                                 |

It also closes a client's connections past 16, and one that asks for nothing
within five seconds, so one phone cannot keep the others out.

The app answers over IPv4 alone, because an IPv6 client on the network has a
public address. No other origin may read an answer.

## The pages

Every other path answers the frontend's one page, which routes between its pages
itself. The page's
[content security policy](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/CSP)
allows its own files, its inline scripts by their hashes, and covers from
Discogs. Covers load from Discogs on the phone, and everything else from this
machine.

## The live stream

`GET /api/live` streams the [live state](debugging.md) as
[server-sent events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events):
the state now, then at each change, and again after 15 seconds without one. The
state is `null` while the listening process cannot be reached. Every client
shares one watch of that process.

## The panel

`GET /api/panel/picture` answers with a PNG of what the panel was last painted
with, from the listening process. It is 404 before the first paint, 409 where
the panel is off, and 503 where the listening process does not answer.

`GET /api/panel/previews/{slot}` answers with a PNG of an idle screen as it
would be painted now, drawn here from the install's files. `X-Sparse` is `true`
where the rotation would pass the screen over. It is 404 where the screen has
nothing to show, and 501 without the `eink` extra. A company not yet placed is
left off the map, because the listening process looks companies up.

## The collection

| Request                    | What it answers                                                                                                                                                             |
| -------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /api/collection`      | Every release, with what it is searched by and its plays, and when it was fetched                                                                                           |
| `GET /api/collection/{id}` | One release by its Discogs ID, with its tracklist, companies, origins, plays, facts told and suggestions. A release that has left the collection has what the history holds |

Each is read from the caches as they are now, with the same durations the
listening process tracks by. A cover is the Discogs image's address, which the
phone loads itself.

## The timeline

`GET /api/history` answers the last 14 days with a side on them, newest first:
each side in the day it went on, with the record and its tracks.
`?before=YYYY-MM-DD` answers the days before one, and each answer's `before` is
the next to ask with. Days are the machine's own. A side still playing has no
end, and a record that has left the collection keeps the name the history gave
it. A side that stopped before the run-out ended early: the needle was lifted or
the process stopped, which the history does not tell apart.

## Suggestions

`GET /api/suggestions` answers the ten records that
[the suggestion](suggestions.md) ranks first now, and the tags to choose from.
It is advice: nothing is written, so asking holds no record back later.

| Parameter          | What it does                                                                  |
| ------------------ | ----------------------------------------------------------------------------- |
| `after={id}`       | Ranks against the record that just played, and leaves it out                  |
| `tag={tag}`        | Keeps the records with a genre or a style                                     |
| `minutes={n}`      | Keeps the records at most that long                                           |
| `side_minutes={n}` | Keeps the records with a side at most that long                               |
| `unknown=true`     | Keeps a record whose durations are unknown, which a time otherwise leaves out |
| `this_hour=true`   | Ranks by what is played within three hours of this time of day first          |

## Stats

| Request                      | What it answers                                                                                            |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `GET /api/stats`             | What was listened to over the days from the first through the last: by day, hour, decade, genre and record |
| `GET /api/stats/connections` | The names credited on more than one record                                                                 |
| `GET /api/stats/origins`     | Where each record was made, as far as the companies' places are known                                      |
| `GET /api/stats/land`        | The land and borders the map of them is drawn on                                                           |
| `GET /api/stats/traces`      | The tracks heard in each of the newest 20 journals that hold any                                           |

They are counted by the code the panel's screens are, so the two agree over the
same days. The range is chosen by its days, which are the machine's own:

| Parameter          | What it does                                                        |
| ------------------ | ------------------------------------------------------------------- |
| `last=YYYY-MM-DD`  | Ends the range on a day, or today without it                        |
| `first=YYYY-MM-DD` | Begins the range on a day                                           |
| `days={n}`         | Counts that many days through the last, where no first is asked for |
| `days=all`         | Begins the range with the history, where no first is asked for      |

Without `first` or `days` it is 365 days. Either end outside the history is
moved to its nearest day.

## Changes

| Request                        | What it does                                           |
| ------------------------------ | ------------------------------------------------------ |
| `POST /api/panel/next`         | Shows the next idle screen now, as `next-screen` does  |
| `POST /api/panel/show/{slot}`  | Shows an idle screen now, as `set-screen` does         |
| `POST /api/panel/queue/{slot}` | Queues an idle screen, as `queue-screen` does          |
| `POST /api/panel/unqueue`      | Drops the queued idle screen, as `unqueue-screen` does |
| `POST /api/renewals/{name}`    | Renews a cache, as `renew` does                        |

The listening process takes each, so the rules are the command line's. A change
it makes is answered 204 with no body. One it refuses is answered 409 with its
reason, as is a screen to show while another is being shown. One it does not
answer within a minute is answered 503, though it may still make the change.

## As a service

`now-spinning web-unit` prints a systemd unit for the web process, as
`service-unit` does for the listening one. It caps memory at 384 MB, yields the
processor to the listening process, and may write no file outside its own
temporary directory. It stays stopped where the config is wrong, `[web]` is off
or the `web` extra is missing.

## Appendix: in the code

- `now_spinning/web/server.py`: the server and its limits
- `now_spinning/web/app.py`: the routes
- `now_spinning/web/guard.py`: the checks on every request
- `now_spinning/web/changes.py`: the changes, relayed to the listening process
- `now_spinning/web/answers.py`: the shape of an answer and a refusal
- `now_spinning/web/install.py`: the history and the collection, as they are now
- `now_spinning/web/collection.py`: the collection and one release
- `now_spinning/collection/reader.py`: the collection another process keeps
- `now_spinning/web/history.py` and `now_spinning/stats/timeline.py`: the
  timeline
- `now_spinning/web/origins.py`: where a record was made
- `now_spinning/web/suggestions.py`: the suggestions
- `now_spinning/web/stats.py`: the stats
- `now_spinning/web/pages.py`: the frontend's page, its policy and its files
- `web/`: the frontend, which `scripts/build-web` builds into
  `now_spinning/web/static/`
- `scripts/web-types`: the frontend's types, from what the routes answer
- `now_spinning/web/panel.py`: the panel's picture and previews
- `now_spinning/web/previews.py`: the idle screens drawn for a preview
- `now_spinning/web/relay.py`: waiting on the listening process
- `now_spinning/web/live.py`: the one watch the clients share
- `now_spinning/control.py`: `ControlClient`, which asks the listening process
- `tests/web/`
