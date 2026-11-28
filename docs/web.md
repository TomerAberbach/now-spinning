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

## The live stream

`GET /api/live` streams the [live state](debugging.md) as
[server-sent events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events):
the state now, then at each change. The state is `null` while the listening
process cannot be reached. Every client shares one watch of that process.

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
- `now_spinning/web/live.py`: the one watch the clients share
- `now_spinning/control.py`: `ControlClient`, which asks the listening process
- `tests/web/`
