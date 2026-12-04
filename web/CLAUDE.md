# The frontend

- `app/api/answers.ts` is generated. Run
  `uv run python scripts/web/answer_types.py` instead of editing it
- Run `pnpm dev` beside a running `now-spinning web`, with `[web] port = 8080`
  in its config
- Add no inline styles or scripts, and load nothing but covers from another
  origin. The page's content security policy blocks everything else
- Never write "the Pi" in the text people see
