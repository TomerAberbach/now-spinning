# The web process

- This process writes nothing and looks nothing up. It reads the install's files
  and sends each change to the listening process as a fixed control command.
  Never relay a client's bytes to the control socket, which also takes `record`
  and `snapshot`
- Make every change a `POST`. The guard lets a `GET` through from any origin
- Run `uv run python scripts/web/answer_types.py` after changing what a route
  answers, and add a new answer to that script
- Import this package only from `__main__`, because the `web` extra is optional
