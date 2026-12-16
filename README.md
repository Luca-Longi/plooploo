# plooploo
p loop loo

## Daily X Posting Reliability

Posting is backed by three independent layers so GitHub Actions cron throttling
cannot cause a daily piece to be skipped:

1. **Windows Scheduled Task (`PlooplooXPostingCheck`)**: runs silently every
   15 minutes via `.github/scripts/run_x_post_check.vbs` →
   `.github/scripts/check_x_post.ps1` whenever the PC is awake and online
   (`StartWhenAvailable` catches up immediately on wake). It reads live
   `render_log.json` from GitHub, checks the rotating Rome/Paris target hour,
   skips if already tweeted or if a workflow run is already active, and triggers
   `workflow_dispatch` on `tweet.yml` via `gh` (bypassing GitHub's throttled
   schedule queue). Use `-CheckOnly` to inspect live state without dispatching.
   Logs are stored in `%LOCALAPPDATA%\Plooploo\x_posting_check.log`.
2. **Pre-render catch-up in `generate_daily.py`**: when `PlooplooDailyRender`
   wakes the PC at 01:00 CET, it checks whether the previous piece is still
   unposted and eligible before overwriting `assets/daily_loop.webm`. If so, it
   dispatches `tweet.yml`, waits for the receipt commit, and pulls `main` before
   rendering the next piece.
3. **GitHub Actions triggers (`tweet.yml`)**: `on: schedule` (`7,37 * * * *`)
   and `on: push` provide cloud-side checks. All triggers share the same
   serialized workflow (`concurrency: daily-x-post`).

Each piece keeps its rotating target hour in Central European local time
(CET/CEST, the same time as Rome), between 04:00 and 18:00. The first run after
that hour publishes; later runs skip pieces already recorded in
`render_log.json`.

Checks run before publishing dependencies are installed. Later checks can catch
up after midnight while the same render is still current and less than 24 hours
old. Before publishing, the workflow re-checks `origin/main` to ensure the piece
was neither replaced nor already recorded, and retries transient X API HTTP
rejections (403/429/5xx) with backoff while never retrying timeouts or duplicate
errors.

To publish early, run **Tweet Daily Render** manually with `force` enabled.
This bypasses the target hour for the current render within its 24-hour window
and still skips a piece already recorded as posted.
Posts made directly on X are not detected automatically.

After X returns a post ID, the workflow saves a receipt artifact and retries
saving the posting record against the latest `main`. Concurrent render updates
are preserved. If all save attempts fail, recover `tweet_receipt.json` from the
run's artifact and save its `last_tweeted` record before retrying publication.
An X timeout may leave the outcome unknown. Check the account before manually
retrying such a failure.
