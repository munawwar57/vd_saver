# vd_saver API

Not deployed yet. Open tasks and next steps are in [REMAINING_WORK.md](REMAINING_WORK.md).

Looks up a public video post from its URL, using only the platforms' official APIs.

`POST /api/v1/extract` with header `X-API-Key` and body `{"url": "https://..."}`. `GET /health` needs no key.

Every reply has `success`, `platform`, `video_title`, `thumbnail`, `available_formats`, `download_url` and
`error` (`null`, or `{"code", "message"}`). Download URLs are checked to be real MP4 files before they are
returned. They are temporary, so use them straight away.

| Platform | What the official API allows |
| --- | --- |
| Facebook | Videos that the server's Page or User token can read |
| Instagram | Posts of the connected account, or of professional accounts when the URL contains the username |
| Threads | Posts of the connected account, or of public profiles once Meta approves `threads_profile_discovery` |
| TikTok | No video file, so the result is always `download_unavailable` |

Run: `pip install -r requirements-dev.txt`, set the variables in `.env.example`, then
`uvicorn app.main:app --port 8080`. Test: `python -m pytest`; `tests/test_live.py` checks a running server.

On Render, deploy `render.yaml` as a Blueprint; it generates `API_KEYS`.

On Replit, put the variables in Secrets and publish; `.replit` holds the build and start commands. The rate
limit is counted per server instance, so set the deployment's maximum to 1 instance for an exact limit.
