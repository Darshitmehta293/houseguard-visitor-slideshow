# Design Assumptions (`ASSUMPTIONS.md`)

Every gap in the assignment requirements is documented below along with the chosen solution and rationale.

## 1. How a Returning Visitor Is Identified
- **Assumption:** Returning visitors are identified by their **normalized 10-digit mobile number** (`visitors.phone`, stored as `UNIQUE`), rather than by name alone or facial recognition.
- **Why:** Names frequently collide (e.g., two different visitors named "Ravi"), and facial recognition adds heavy ML dependencies, latency, and biometric privacy concerns. A mobile number is already collected during check-in, handles formatting variations (`+91`, leading `0`, spaces, hyphens), and reliably links repeat visits to the same `visitor_id`.
- **Trade-off:** Without SMS OTP verification, a guest could type someone else's phone number. We treat this as an acceptable trade-off for a zero-cost, offline-capable door check-in system, with admin deny/block controls as the safeguard.

## 2. Returning Visitor Slideshow Behavior
- **Assumption:** When a returning visitor checks in, the TV slideshow displays their **new photo(s) first**, followed by up to **5 most recent previous photos** (`MAX_PREVIOUS_PHOTOS = 5`) from earlier non-denied, non-blocked visits (`status IN ('approved', 'expired', 'pending')`).
- **Why:** Showing previous photos helps residents immediately recognize a repeat visitor, while capping at 5 previous photos prevents a frequent visitor from monopolizing the TV slideshow when multiple guests are waiting. Denied/blocked visits are excluded from history playback.

## 3. Slideshow Duration & Rotation
- **Assumption:** Two separate durations govern the slideshow:
  1. **Visit display duration (`EXPIRY_MINUTES`, default `10` min, range `1–120`):** How long a pending visit remains active on the TVs before automatically expiring if the admin hasn't approved or denied it.
  2. **Per-slide duration (`SLIDE_SECONDS`, default `7` sec, range `2–60`):** How long each individual photo slide stays on screen before advancing to the next photo.
- **Why:** Visitors may upload multiple photos (or have previous photos), and multiple visitors may be waiting simultaneously. Separating visit lifetime from per-slide rotation ensures every photo gets seen without leaving old visitors on screen indefinitely.

## 4. Multiple Photos per Visit
- **Assumption:** Each visitor can upload **1 to 5 photos** (`MAX_PHOTOS_PER_VISIT = 5`) per check-in via camera capture or gallery upload.
- **Why:** The requirement specifies "name and photos" (plural). Allowing up to 5 photos supports multi-angle or group check-ins while bounding server memory, disk usage, and slideshow length.

## 5. Privacy and Consent
- **Assumption:**
  1. Guests must explicitly check a **required consent checkbox** before submitting, acknowledging that their name and photos will be shown on the house TV/display screens and stored for `RETENTION_DAYS` (default `7` days). Both client-side UI and `POST /api/visit` enforce this.
  2. All uploaded photos have **EXIF/GPS metadata stripped** by re-encoding via Pillow.
  3. Photos are **never publicly browsable**: `/photo/<filename>` requires either an authenticated admin session or a valid floor display secret `?key=...`.
  4. Photos are **automatically deleted** from disk and unlinked from the database after `RETENTION_DAYS` by a background cleanup thread.
  5. When a visitor is **denied**, their phone number is blocked; future submissions show the normal confirmation screen to avoid confrontation at the door, but never appear on the TVs.

## 6. File Validation & Upload Size Limits
- **Assumption:**
  - Maximum HTTP request payload is **12 MB** (`MAX_CONTENT_LENGTH = 12 * 1024 * 1024`), returning HTTP `413` if exceeded.
  - Client-side JavaScript (`guest.js`) pre-compresses and resizes images to max `1024px` JPEG (`quality=0.82`) before upload so mobile uploads over cellular data stay fast.
  - Server-side validation (`save_photo` in `app.py`) verifies every upload by decoding it with Pillow (`Image.open` + `load()`), limits decompression bombs (`Image.MAX_IMAGE_PIXELS = 25_000_000`), enforces minimum dimensions (`>= 40px`), transposes orientation, and re-encodes as `1280px`-bounded JPEG. Invalid or non-image files return HTTP `400`.

## 7. Concurrent Uploads (Multiple People Uploading at Once)
- **Assumption:**
  - **Database concurrency:** SQLite runs in **WAL mode** (`PRAGMA journal_mode=WAL`) with `timeout=10`, allowing concurrent readers (TV displays polling) and writers (guests uploading) without lock failures.
  - **Filename collisions:** Every saved photo is assigned a cryptographically random 32-hex-character filename (`secrets.token_hex(16).jpg`).
  - **Display queuing:** Active pending visits are ordered `created_at ASC, id ASC`. When a new guest arrives, the TV immediately jumps to their first slide so residents notice them right away, then cycles through all slides of all waiting visitors.
  - **Abuse protection:** Thread-safe in-memory `RateLimiter` caps submissions at 8 per IP and 3 per phone number per 10-minute window.

## 8. Smart TV Compatibility
- **Assumption:** Smart TV built-in browsers vary widely and often lack modern ES6+ or reliable WebSocket support. `static/display.js` is written in **strict ES5** using `XMLHttpRequest` polling every 3 seconds, verified by automated regex checks in `tests/test_flow.py`.
