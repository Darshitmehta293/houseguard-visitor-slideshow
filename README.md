# HouseGuard

Guests scan a QR code at the door, enter phone, name and a photo. The photo appears on the TV on every floor until you approve or deny it from the admin panel. TVs show a black screen when nobody is waiting.

## How it works

```
Guest phone -> /g/<token> form -> POST /api/visit -> SQLite + photo on disk
TV (Chrome) -> /display/<floor>?key=... -> polls /api/display/<floor> every 3 s
Admin       -> /admin (password) -> approve / deny, history, visitors, QR, settings
```

Visit lifecycle: `pending` (on TVs) -> `approved` | `denied` | `expired`.
Deny also blocks the phone number. A blocked number sees the normal "thank you" screen but never reaches the TVs; the attempt is logged under History -> "Blocked attempts". Unblock from the Visitors tab.

## Run it

```bash
pip install -r requirements.txt
python app.py                       # http://localhost:8000/admin
```

On first run an admin password is printed and saved in `data/admin_password.txt`. To choose your own, set `ADMIN_PASSWORD`.

Tests: `python tests/test_flow.py`

## Settings (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `PUBLIC_BASE_URL` | request host | Public https address used in the QR code and TV links. **Set this**, or guests on mobile data get a localhost link. |
| `ADMIN_PASSWORD` | generated | Admin login |
| `DATA_DIR` | `./data` | Database, photos, secrets. Keep it on persistent storage. |
| `EXPIRY_MINUTES` | 10 | Time a guest stays on the TVs (also editable in Settings) |
| `RETENTION_DAYS` | 7 | Photos are deleted after this many days |
| `NUM_FLOORS` | 3 | Number of TV display links |
| `TRUST_PROXY` | off | Set to `1` behind a reverse proxy or tunnel so rate limiting sees real IPs |
| `PORT` | 8000 | Port for `python app.py` |

## Deploying (guests need an https link they can reach on mobile data)

Camera access in phone browsers requires https.

1. **Cloud host** (Render, Railway, Fly.io): run `gunicorn -w 2 -b 0.0.0.0:$PORT app:app`, attach a persistent disk, point `DATA_DIR` at it, set `PUBLIC_BASE_URL` and `ADMIN_PASSWORD`. Simplest option, but the disk must persist or you lose the database.
2. **Home PC / Raspberry Pi + Cloudflare Tunnel**: run the app locally and expose it with a free Cloudflare Tunnel, which gives you https without opening router ports. Set `PUBLIC_BASE_URL` to the tunnel address and `TRUST_PROXY=1`. Everything stays in your house, but if the PC or internet is down, the system is down.

Use one worker process per disk (`-w 2` is fine; SQLite handles it).

## Setting up the TVs

1. Admin -> Settings -> TV screens. Open each floor's link in that TV's browser with `&test=1` on the end. You should see a green status page showing the floor, "Connected to server", screen size and browser. Do this on every TV before relying on the system.
2. Remove `&test=1`, bookmark the link, and set it as the browser's home page if the TV allows.
3. Turn off the TV's sleep timer and screensaver, or the screen will go dark or show ads.
4. A small dim red dot in the top-right corner means the TV cannot reach the server.

The display script is plain ES5 and uses simple polling (no WebSockets), so it works on old smart-TV browsers. If a TV's built-in browser still struggles, a Fire TV Stick or Google TV streamer with Chrome fixes it.

## Security notes

- The QR link contains a secret token. Settings -> "Generate a new QR code" invalidates the printed one if it leaks.
- Submissions are rate limited per IP (8 per 10 min) and per phone (3 per 10 min); admin login is also limited.
- TV links contain a secret key; photos are only served to the admin or to a TV with a valid key.
- Uploaded photos are re-encoded, resized and stripped of EXIF/GPS data.
- There is no phone verification (OTP), so a guest can type someone else's number. Adding an SMS OTP step is the natural next upgrade.
- The form tells guests how long details are kept (default 7 days). Keep that text accurate if you change `RETENTION_DAYS`.
