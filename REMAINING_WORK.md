# Remaining work

Handoff for the next developer or AI agent. Last updated 2026-12-18. Read this first, then `README.md`.
Update this file whenever a task below is finished or a fact here changes.

## Where things stand

| Area | State |
| --- | --- |
| API code (FastAPI) | Done |
| Automated tests | 86 pass. Platform replies in them are simulated |
| Local server over real HTTP | Checked: health, API key, rate limit, URL validation, errors |
| Hosting | **Not deployed.** No public URL exists |
| Facebook, Instagram, Threads downloads | **Never verified.** No Meta tokens were available |
| TikTok downloads | Not possible: the official API returns no video file |

Start with task 1. Task 2 needs task 1. Task 3 does not depend on hosting and can be done first or in parallel.

## Rules set by the owner

- Use official APIs or other authorized public sources only. No page scraping, `yt-dlp`, cookies, logins,
  private endpoints, or bypassing of private accounts, DRM or anti-bot protection.
- Never invent a download URL. If the official API gives no file, return a clear error.
- Never say a platform works until `tests/test_live.py` passes for it with a real token.
- Never commit secrets. This repository is public.
- Keep the code small. Do not touch the owner's Android app.
- Anything that costs money or needs card details, passwords or account approval is done by the owner.

## Code map

| File | Purpose |
| --- | --- |
| `app/main.py` | Routes, API key check, rate limit, body size limit, error responses |
| `app/urls.py` | URL validation, platform recognition, share-link resolving, SSRF protection |
| `app/platforms.py` | Official API calls per platform, MP4 check |
| `app/errors.py` | The error type that becomes JSON |
| `tests/test_api.py` | Automated tests with simulated platform replies |
| `tests/test_live.py` | Tests against a running server and the real platforms |
| `render.yaml`, `.replit` | Deployment settings for Render and Replit. Neither has been run yet |
| `.env.example` | Every environment variable, with comments |

## Set up locally (PowerShell)

Python 3.13 was used for testing. Run these from the repository folder:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
```

Expected: `86 passed, 5 skipped`. The skipped tests are the live ones.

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

Expected without Meta tokens: `2 passed, 3 skipped` (health check and API key check).

**Done when:** `GET /health` returns `{"status":"ok"}` from the public URL and those 2 tests pass.

## Task 3: Connect Facebook, Instagram and Threads

**Owner must do:** create an app at <https://developers.facebook.com/apps>, get the tokens, and enter them as
environment variables on the host. Restart or redeploy afterwards.

| Platform | Variables | Needed from Meta |
| --- | --- | --- |
| Facebook | `FACEBOOK_ACCESS_TOKEN` | A Page or User access token. Reading videos of a managed Page needs `pages_read_engagement` |
| Instagram | `INSTAGRAM_ACCESS_TOKEN`, `INSTAGRAM_USER_ID` | A professional Instagram account linked to a Facebook Page, and a Facebook User token with `instagram_basic`, `instagram_manage_insights` and `pages_read_engagement` |
| Threads | `THREADS_ACCESS_TOKEN` | A Threads user token with `threads_basic`. Other people's public posts also need `threads_profile_discovery` |

- Reading data of people who have no role on the Meta app generally needs Meta's App Review.
- Before approval, `threads_profile_discovery` can only read a few official Meta accounts, such as `@meta`.
- Tokens expire. Use long-lived ones: User and Threads tokens last about 60 days, while a Page token made from a
  long-lived User token has no expiry date. The code does not refresh tokens. Once a token expires, requests
  return `platform_not_configured`.

References: [long-lived tokens](https://developers.facebook.com/documentation/facebook-login/guides/access-tokens/get-long-lived),
[Threads tokens](https://developers.facebook.com/documentation/threads/get-started/long-lived-tokens),
[Instagram Business Discovery](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-facebook-login/business-discovery),
[Facebook Video](https://developers.facebook.com/docs/graph-api/reference/video),
[Threads posts](https://developers.facebook.com/docs/threads/threads-media).

**Done when:** the variables are set and requests no longer return `platform_not_configured`.

## Task 4: Prove that each platform really works

Needs task 3, and a running server (local or deployed). Use a video the token is allowed to read; the owner's own
post is best. Set only the platforms being tested:

```powershell
$env:LIVE_FACEBOOK_URL = "https://www.facebook.com/PAGE/videos/VIDEO_ID"
$env:LIVE_INSTAGRAM_URL = "https://www.instagram.com/USERNAME/reel/SHORTCODE/"
$env:LIVE_THREADS_URL = "https://www.threads.com/@USERNAME/post/SHORTCODE"
.venv\Scripts\python.exe -m pytest -q tests/test_live.py
```

`BASE_URL` and `API_KEY` must also be set, as in task 2. Each test checks that the API succeeds and that the
download URL serves a real MP4.

Check these points first, because they come from Meta's documentation and were never tried with a valid token:

- Facebook still returns `source`. The documentation page lists it but also carries a notice about a feature
  removed after Graph API v3.2.
- Instagram returns `media_url` through Business Discovery, and its `.after(cursor)` paging works.
- Threads `profile_posts` returns `shortcode` and `media_url`.
- Media files are on `*.fbcdn.net` or `*.cdninstagram.com`. Any other host is rejected; see `MEDIA_HOSTS` in
  `app/platforms.py`.

If one is wrong, fix `app/platforms.py`, update `tests/test_api.py` to match the real reply, and rerun all tests.

**Done when:** the live test passes for the platform, and `README.md` names it as verified with the date.

## What the errors mean

| Code | Meaning | What to do |
| --- | --- | --- |
| `server_misconfigured` | `API_KEYS` is not set | Set it on the host |
| `unauthorized` | Missing or wrong `X-API-Key` header | Send the right key |
| `rate_limited` | Over the limit for that key | Wait, or raise `RATE_LIMIT_PER_MINUTE` |
| `platform_not_configured` | Token missing, invalid or expired | Task 3 |
| `access_denied` | The token lacks a permission | Add the permission or get App Review |
| `video_not_found` | Missing, private, or not readable with this token | Try the account owner's own video |
| `download_unavailable` | The API gave no usable file | Expected for TikTok, licensed music, or when downloads are turned off |
| `unresolved_link` | A short share link did not lead to a video | Use the full video URL |
| `invalid_request`, `invalid_url` | The request body or the link is wrong | Fix the request |
| `unsupported_platform` | The link is not from one of the four platforms | Nothing to fix |
| `upstream_rate_limited` | Meta's own API limit was reached | Wait and try again |
| `upstream_error`, `upstream_timeout` | The platform failed or was too slow | Retry. If it continues, test the token in Meta's Graph API Explorer |
| `http_error`, `internal_error` | Wrong path or method, or a bug in this service | Check the URL, then the host's logs |

## Known limits

These are not bugs. Change them only if the owner asks.

- An Instagram link without a username, like `/reel/CODE`, only finds posts of the connected account. The official
  API has no lookup by link, so most links copied from the Instagram app cannot be resolved for other accounts.
- Instagram and Threads search only the newest posts: up to 5 pages (about 250 and 500 posts). See `MAX_PAGES`.
- Meta gives one file per video, so `available_formats` normally has one entry.
- `quality` is `null` when the MP4 stores its size information at the end of the file.
- Posts with several photos or videos return `not_a_video`.
- The rate limit is kept in memory per server instance and resets on restart.
- All users of one API key share its limit. A key built into a mobile app can be extracted, and every user of the
  app would share 60 requests per minute.
- Meta's and TikTok's oEmbed endpoints are not used on purpose. Meta restricts theirs to showing embeds, and
  TikTok's returned no title or thumbnail and accepted a video ID that does not exist.
