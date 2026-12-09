# HouseGuard — Visitor Photo Slideshow

Guests scan a QR code at the door, enter their mobile number, name, and 1–5 photos (with explicit display consent). As soon as an upload completes, their photos play in a slideshow on the smart TV / computer display for a configurable duration. **If the person is visiting again, the slideshow automatically plays both their new photo(s) and their previous photos.** Admins can approve or deny/block visitors from the admin panel.

## Documentation

- [ASSUMPTIONS.md](ASSUMPTIONS.md) — Every requirement gap filled and why each option was chosen
- [ARCHITECTURE.md](ARCHITECTURE.md) — Tech stack rationale, data model, and system diagrams
- [AI_LOG.md](AI_LOG.md) — Key AI prompts, mistakes caught, and fixes applied
- [.env.example](.env.example) — Environment variable template (placeholder values only)

## Tech Stack

- **Backend:** Python 3, Flask 3, Gunicorn
- **Database:** SQLite (WAL mode for concurrent uploads + display polling)
- **Image Processing:** Pillow (EXIF/GPS stripping, pixel-bomb protection, JPEG normalization)
- **QR Codes:** `qrcode[pil]`
- **Frontend:** Vanilla HTML/CSS/JS (mobile guest check-in & admin panel) + strict ES5 `XMLHttpRequest` polling (smart TV display)

## How It Works

```
Guest phone -> /g/<token> form -> POST /api/visit -> SQLite (WAL) + stripped JPEGs on disk
TV (Chrome) -> /display/<floor>?key=... -> polls /api/display/<floor> every 3 s
Admin       -> /admin (password) -> approve / deny, history, visitors, QR, settings
```

Visit lifecycle: `pending` (on TVs) -> `approved` | `denied` | `expired`.
Deny also blocks the phone number. A blocked number sees the normal "thank you" screen but never reaches the TVs; the attempt is logged under History -> "Blocked attempts". Unblock from the Visitors tab.

## Setup & Run

```bash
pip install -r requirements.txt
cp .env.example .env                # optional: customize environment variables
python app.py                       # http://localhost:8000/admin
```

On first run an admin password is printed and saved in `data/admin_password.txt`. To choose your own, set `ADMIN_PASSWORD`.

### Tests

```bash
python tests/test_flow.py
```

Runs 73 end-to-end automated checks covering auth, validation, consent enforcement, multi-photo uploads, returning-visitor slideshow history, concurrent uploads, EXIF stripping, retention cleanup, rate limiting, and ES5 compatibility.

## Settings (Environment Variables)

See [.env.example](.env.example) for a ready-to-copy template.

| Variable | Default | Meaning |
|---|---|---|
| `PUBLIC_BASE_URL` | request host | Public https address used in the QR code and TV links. **Set this**, or guests on mobile data get a localhost link. |
| `ADMIN_PASSWORD` | generated | Admin login password |
| `DATA_DIR` | `./data` | Database, photos, secrets. Keep it on persistent storage. |
| `EXPIRY_MINUTES` | 10 | Time (minutes) a guest stays on the TVs (also editable in Settings) |
| `SLIDE_SECONDS` | 7 | Duration (seconds) each photo slide is displayed (also editable in Settings) |
| `RETENTION_DAYS` | 7 | Photos are deleted after this many days |
| `NUM_FLOORS` | 3 | Number of TV display links |
| `TRUST_PROXY` | off | Set to `1` behind a reverse proxy or tunnel so rate limiting sees real IPs |
| `PORT` | 8000 | Port for `python app.py` |

## Deploying

Camera access in phone browsers requires HTTPS.

1. **Cloud host** (Render, Railway, Fly.io): run `gunicorn -w 2 -b 0.0.0.0:$PORT app:app`, attach a persistent disk, point `DATA_DIR` at it, set `PUBLIC_BASE_URL` and `ADMIN_PASSWORD`.
2. **Home PC / Raspberry Pi + Cloudflare Tunnel**: run locally and expose with a free Cloudflare Tunnel (`PUBLIC_BASE_URL` = tunnel URL, `TRUST_PROXY=1`).

## Setting Up the TVs

1. Admin -> Settings -> TV screens. Open each floor's link in that TV's browser with `&test=1` on the end to verify connection, screen size, and browser compatibility.
2. Remove `&test=1`, bookmark the link, and set it as the browser's home page if the TV allows.
3. Turn off the TV's sleep timer and screensaver. A small dim red dot in the top-right corner means the TV cannot reach the server.

## Security Notes

- The QR link contains a secret token; Settings -> "Generate a new QR code" invalidates old printed codes.
- Submissions are rate-limited per IP (8 per 10 min) and per phone (3 per 10 min); admin login is also rate-limited.
- TV links contain a secret key; `/photo/<name>` is only served to the admin or to a TV with a valid key.
- Uploaded photos are re-encoded, resized, and stripped of EXIF/GPS metadata.
