# vd_saver API

Not deployed yet. Open tasks and next steps are in [REMAINING_WORK.md](REMAINING_WORK.md).

Looks up a public video post from its URL and returns direct download links. It reads the public page with
[yt-dlp](https://github.com/yt-dlp/yt-dlp), so nobody has to log in, connect an account or provide a platform token.

## Platforms

Last checked against the real platforms on 2026-12-18, with a server on a developer PC:

| Platform | State | Checked |
| --- | --- | --- |
| Facebook | **Works** | `/reel/ID`, `/PAGE/videos/ID`, `/video.php?v=ID`, `/watch/?v=ID` |
| Instagram | **Works** | `/reel/CODE`, `/p/CODE`, posts with several videos (`?img_index=N`) |
| LinkedIn | **Works** | `/posts/...`, `/feed/update/urn:li:activity:ID`, `/embed/feed/update/urn:li:ugcPost:ID` |
| Pinterest | **Works** | `/pin/ID`, including idea pins and country sites such as `pinterest.co.uk` |
| TikTok | **Does not work** | Every request got an anti-bot page. The reply is `platform_blocked` |
| Threads | **Not supported** without a token | yt-dlp cannot read Threads. The reply is `platform_not_configured` |

Not checked with a live link: `fb.watch`, `facebook.com/share/...`, `instagram.com/share/...`, Facebook post, group and
`story.php` links, `lnkd.in` and `pin.it` short links, LinkedIn posts without a video, and Threads with a token. The code handles
them and automated tests cover them, but with simulated replies.

A pin that only embeds a video from another site, such as Vimeo, is answered with `download_unavailable`.

This service does not get around protections. It never logs in, sends no account cookies, does not solve bot checks,
does not imitate a browser's network fingerprint, and does not fake its country, although yt-dlp can do some of that.

**Terms of service:** the `robots.txt` of Facebook, Instagram, Threads and LinkedIn forbids automated access without
permission, and Pinterest's disallows every page for crawlers it has not listed. App stores have their own rules about
video downloaders. Check both before you publish.

## API

`POST /api/v1/extract` with the header `X-API-Key`. `GET /health` needs no key.

```json
{"url": "https://www.instagram.com/reel/Chunk8-jurw/"}
```

```json
{
  "success": true,
  "platform": "instagram",
  "video_title": "Gingerton ...",
  "thumbnail": "https://....fbcdn.net/....jpg?...",
  "available_formats": [
    {"quality": "720p", "width": 720, "height": 1280, "format": "mp4", "size_bytes": 1949801, "url": "https://..."},
    {"quality": "480p", "width": 480, "height": 854, "format": "mp4", "size_bytes": 918120, "url": "https://..."}
  ],
  "download_url": "https://...",
  "error": null
}
```

- Formats are sorted best first, and `download_url` is the best one. Each is a complete file with its sound.
- Every link was checked a moment earlier: it serves a real MP4 to a client that sends no special headers.
- Links expire. Use them straight away and ask again when one stops working.
- `quality`, `width`, `height`, `size_bytes`, `video_title` and `thumbnail` can be `null`.

A failure has the same fields, with `success` set to `false` and `error` filled in:

```json
{"success": false, "platform": "facebook", "video_title": null, "thumbnail": null, "available_formats": [],
 "download_url": null, "error": {"code": "login_required", "message": "The platform only shows this video to logged-in users."}}
```

All codes are listed in [REMAINING_WORK.md](REMAINING_WORK.md#what-the-errors-mean).

**More detail:** add `"details": true` to the request to also get `duration` (seconds or `null`), and `format_id`,
`has_video` and `has_audio` for each format. The list then ends with the separate video-only and audio-only files, which
can have a higher resolution but have to be merged by the client. Without this option the reply has exactly the fields
shown above, so that an app with a strict JSON parser keeps working.

## Run and test

Needs Python 3.11 or newer. FFmpeg is not needed, because nothing is merged or converted on the server.

```
pip install -r requirements-dev.txt
uvicorn app.main:app --port 8080
python -m pytest
```

Set `API_KEYS` first. [.env.example](.env.example) lists every variable. `tests/test_live.py` checks a running server
against the real platforms; its first lines explain how to use it.

## Deploy

- **Render:** deploy `render.yaml` as a Blueprint. It generates `API_KEYS`.
- **Replit:** put `API_KEYS` in Secrets and publish. `.replit` holds the build and start commands.
- **Elsewhere:** build with `pip install -r requirements.txt` and start with
  `uvicorn app.main:app --host 0.0.0.0 --port $PORT --no-access-log`.

Run one instance with one worker process. The rate limit, the job limit and the cache are counted per process.

## Update yt-dlp

Platforms change their pages often. When `upstream_error` or `video_not_found` becomes common for links that open in a
private browser window, yt-dlp probably needs an update:

1. Put the newest version from <https://pypi.org/project/yt-dlp/> in `requirements.txt`.
2. Install it and run `python -m pytest`. `app/core/network.py` replaces yt-dlp's internal network classes, so a failure
   in `test_network.py`, or in the test about the method that is switched off, has to be fixed before deploying.
3. Run `tests/test_live.py` against a local server, then deploy.
