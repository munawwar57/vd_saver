# Remaining work

Handoff for the next developer or AI agent. Last updated 2026-12-18. Read this first, then `README.md`.
Update this file whenever a task below is finished or a fact here changes.

## Where things stand

| Area | State |
| --- | --- |
| API code (FastAPI and yt-dlp) | Done. The reply format is the same as in the first version |
| Automated tests | 250 pass. Platform replies in them are simulated |
| Facebook, Instagram, LinkedIn and Pinterest downloads | **Verified** on 2026-12-18 with a local server and public posts |
| TikTok downloads | **Not working.** TikTok answers with a bot check, which this service must not bypass |
| Threads downloads | **Not supported** without a token. With a token: never verified |
| Hosting | **Not deployed.** No public URL exists |

## Rules set by the owner

The owner replaced the first version's "official APIs only" rule on 2026-12-18: yt-dlp is now the extraction engine.

- Read only what a platform shows publicly. No logins, account cookies, stolen tokens or private endpoints, and no
  bypassing of private accounts, DRM, bot checks or other protection.
- Never invent a download URL. If there is no file, return a clear error.
- Never say a platform works until `tests/test_live.py` passes for it.
- Do not break the Android app: keep the paths, the reply fields and the existing error codes.
- Never commit secrets. This repository is public.
- Keep the code small. Do not touch the owner's Android app.
- Anything that costs money or needs card details, passwords or account approval is done by the owner.

## Code map

| File | Purpose |
| --- | --- |
| `app/main.py` | App setup, body size limit, error replies, health check |
| `app/api/routes.py` | `POST /api/v1/extract` |
| `app/schemas/video.py` | Request and reply fields |
| `app/core/config.py` | Environment variables |
| `app/core/security.py` | API key check and rate limit |
| `app/core/network.py` | The only way out to the internet: host allowlist, SSRF and size limits, deadline |
| `app/services/platform_detector.py` | The platforms and every host that may be contacted for them |
| `app/services/url_validator.py` | URL validation, and resolving of share links |
| `app/services/extractor.py` | Job limits, timeout, short cache |
| `app/services/ytdlp_engine.py` | Runs yt-dlp, and translates its results and errors |
| `app/services/public_pages.py` | Changed yt-dlp extractors for TikTok, LinkedIn and Pinterest, so that only public pages are read |
| `app/services/format_selector.py` | Chooses formats and checks each link |
| `app/services/threads_api.py` | Optional official Threads API, only used when a token is set |
| `app/errors.py` | The error type that becomes JSON |
| `tests/` | `test_api.py` is the Android contract. `test_live.py` uses the real platforms |
| `render.yaml`, `.replit` | Deployment settings for Render and Replit. Neither has been run yet |

## Set up locally (PowerShell)

Python 3.13 was used for testing. Run these from the repository folder:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
```

Expected: `250 passed, 24 skipped`. The skipped tests are the live ones.

Start a local server with a throwaway key:

```powershell
$env:API_KEYS = "local-test-key"
.venv\Scripts\python.exe -m uvicorn app.main:app --port 8080
```

## Task 1: Deploy the API

**Owner must do first:** pick a host and provide an account that can deploy there.

What was found on 2026-12-18:

| Host | Result |
| --- | --- |
| Replit | Import refused: "The Starter plan is unavailable. Choose a paid plan to continue." The free plan closed to new accounts in November 2026. Core was listed at $20 per month |
| Render | Asks for a card even for the $0 plan (temporary $1 hold). Free services sleep after 15 idle minutes, then take about a minute to wake |
| Vercel | Not tried. Its docs support FastAPI with `app/main.py` as the entry point. Check its card requirement, and whether the free plan's terms allow commercial use |

**Render**, once the owner has added a card:

1. Open <https://render.com/deploy?repo=https://github.com/munawwar57/vd_saver>.
2. Enter a Blueprint name, for example `vd-saver`, and check that the price shown is $0.
3. Deploy. `render.yaml` sets the commands, the health check and a generated `API_KEYS` value.
4. The owner copies the key from the service's Environment page.

**Replit**, once the owner has a paid plan:

1. Import `https://github.com/munawwar57/vd_saver` at <https://replit.com/import/github>.
2. The owner adds a secret named `API_KEYS` with a long random value.
3. Publish. `.replit` sets the build and start commands. Set the maximum to 1 instance (see Known limits).

**Any other host:**

- Build: `pip install -r requirements.txt`
- Start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT --no-access-log`
- Health check path: `/health`
- Required variable: `API_KEYS`. Without it, every `/api/v1` request returns `server_misconfigured`.

**Done when:** task 2 passes and the public URL is written in this file and in `README.md`.

## Task 2: Verify the deployed API

Replace the URL and key, and do not save the key in any file:

```powershell
$env:BASE_URL = "https://YOUR-API-URL"
$env:API_KEY = "YOUR-API-KEY"
.venv\Scripts\python.exe -m pytest -q tests/test_live.py
```

Expected: `21 passed, 3 skipped`.

**This is the main open risk.** All platforms were only checked from a developer PC. Platforms often treat the
addresses of hosting companies more strictly, so a deployed server may get `login_required`, `platform_blocked`,
`upstream_rate_limited` or `video_not_found` for posts that work locally. Only this test can show that.

**Done when:** `GET /health` returns `{"status":"ok"}` from the public URL and the Facebook, Instagram, LinkedIn and
Pinterest tests pass.

## Task 3: Check share links

The short links that the Facebook, Instagram, LinkedIn (`lnkd.in`) and Pinterest (`pin.it`) apps create could not be
tested, because no live one was available. Copy a share link of a public video from each app, then run the live tests
with it:

```powershell
$env:LIVE_SHARE_URL = "https://www.facebook.com/share/r/..."
.venv\Scripts\python.exe -m pytest -q tests/test_live.py
```

**Done when:** it passes for all four apps, and `README.md` lists those links as checked.

## Task 4: Check the Android app

The app's source was not available when the backend was changed. `tests/test_api.py` proves that the reply format did not
change, but the app has to be tried too. Points to check:

- It shows `error.message` for codes it does not know. New codes are marked in the table below.
- Its read timeout is at least 30 seconds. A lookup usually takes 3 to 6 seconds, and the server gives up after 25.

## Task 5 (optional): Threads

yt-dlp has no Threads support, and Threads' `robots.txt` forbids automated collection without written permission, so no
page scraper was written. The official API stays available as an option: set `THREADS_ACCESS_TOKEN` to a Threads user
token with `threads_basic`. Other people's public posts also need `threads_profile_discovery`, which Meta has to
approve. Tokens expire after about 60 days. Then run the live tests with `LIVE_THREADS_URL`.

References: [tokens](https://developers.facebook.com/documentation/threads/get-started/long-lived-tokens),
[posts](https://developers.facebook.com/docs/threads/threads-media).

## What the errors mean

Codes marked "new" did not exist in the first version.

| Code | Status | Meaning | What to do |
| --- | --- | --- | --- |
| `invalid_request` | 411, 413, 422 | The request body is wrong | Fix the request |
| `invalid_url` | 400 | Malformed link, or not a link to a single video | Use the link of the video itself |
| `unsupported_platform` | 422 | Not one of the six platforms | Nothing to fix |
| `unresolved_link` | 422 | A short share link did not lead to a video | Use the full video URL |
| `private_video` (new) | 403 | The video is private | Nothing to fix |
| `login_required` (new) | 403 | Only shown to logged-in users, for example because of an age limit | Nothing to fix |
| `access_denied` | 403 | The platform refused access, or blocks the server's region | Nothing to fix |
| `video_not_found` | 404 | Deleted, private or login-only. Platforms often do not say which | Check it in a private browser window |
| `not_a_video` | 422 | The post has no video | Nothing to fix |
| `download_unavailable` | 422 | No complete file is offered, or no link passed the check | Nothing to fix |
| `platform_blocked` (new) | 422 | The platform wants a bot check, or refuses automated requests | Expected for TikTok. From LinkedIn it means that this server is blocked |
| `platform_not_configured` | 503 | Threads without a valid token | Task 5 |
| `rate_limited` | 429 | Over the limit for this API key | Wait, or raise `RATE_LIMIT_PER_MINUTE` |
| `server_busy` (new) | 503 | Too many lookups at once | Wait, or raise `MAX_CONCURRENT_EXTRACTIONS` |
| `upstream_rate_limited` | 503 | The platform limits this server | Wait |
| `upstream_error` | 502 | The platform failed, or its page changed | Retry. If it continues, update yt-dlp |
| `upstream_timeout` | 504 | The lookup took more than 25 seconds | Retry |
| `unauthorized` | 401 | Missing or wrong `X-API-Key` header | Send the right key |
| `server_misconfigured` | 503 | `API_KEYS` is not set | Set it on the host |
| `http_error`, `internal_error` | any, 500 | Wrong path or method, or a bug in this service | Check the URL, then the host's logs |

The log has one line per failed lookup with the reason that yt-dlp gave. URL parameters are removed from it.

## Known limits

These are not bugs. Change them only if the owner asks.

- Facebook sometimes offers its highest resolution only as separate video and audio files. Those are left out of the
  normal reply, because merging them needs FFmpeg, disk space and far more server time.
- A post with several videos returns one: the one that `img_index` names, otherwise the first.
- A Pinterest idea pin with several videos returns the first one.
- Pinterest leaves the MP4 link of idea pins out of some page loads. The page is then loaded again, up to 6 times
  (`MAX_PIN_PAGE_LOADS`). With 6 loads, 24 of 24 lookups worked; with 4, one of 28 ended in `download_unavailable`.
- yt-dlp's own Pinterest extractor calls an internal endpoint, which the rules above exclude. `PinPageIE` reads the
  public page instead, so a yt-dlp update does not repair it when Pinterest changes its page.
- Live streams, stories, highlights and whole profiles are not supported.
- The same video is answered from memory for 2 minutes (`CACHE_TTL_SECONDS`).
- The rate limit is kept in memory per server process and resets on restart.
- All users of one API key share its limit. A key built into a mobile app can be extracted, and every user of the
  app would share 60 requests per minute.
- There is no download proxy, because the links of all working platforms work without one.
