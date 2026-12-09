# AI Collaboration Log (`AI_LOG.md`)

This log documents key prompts, design decisions, and concrete mistakes made by the AI that were caught and fixed during development and auditing.

## Key Interactions

1. **Initial Architecture & Scaffolding**
   - *Prompt:* Design a lightweight visitor check-in and smart-TV display app ("HouseGuard") using Flask, SQLite, and an ES5 TV client so old smart TV browsers work reliably.
   - *Outcome:* Produced the core 3-step guest form, SQLite WAL schema (`visitors`, `visits`, `displays`, `settings`), admin approval/block panel, and ES5 polling display.

2. **EXIF/GPS Stripping & Display Security**
   - *Prompt:* Ensure uploaded photos cannot leak visitor GPS coordinates and cannot be accessed without a valid display key or admin session.
   - *Outcome:* Added Pillow `ImageOps.exif_transpose()` + JPEG re-encoding in `save_photo()`, and gated `/photo/<name>` behind `session.get("admin")` or `any_display_key_ok()`.

3. **Mistake #1 — Missing Returning-Visitor Previous Photos in Slideshow**
   - *What the AI got wrong:* In the initial implementation, `api_display()` queried only `SELECT id, name, photo ... FROM visits WHERE status='pending'`. Even though `visitors` tracked returning guests by `visitor_id`, the TV slideshow **never played their previous photos**—violating the core assignment requirement ("If the person is visiting again, the slideshow also plays their previous photos").
   - *How it was noticed:* During a requirement-by-requirement audit against the assignment PDF, checking `app.py` and `static/display.js` revealed that `api_display()` ignored historical visits completely.
   - *How it was fixed:* Updated `api_display()` to query previous `visit_photos` for the same `visitor_id` (excluding denied/blocked visits, capped at 5), added `returning` and `photos` arrays to the display API, and updated `static/display.js` (in strict ES5) to flatten and label `"Returning visitor - previous photo"` slides.

4. **Mistake #2 — Single-Photo Upload & Missing Explicit Consent Checkbox**
   - *What the AI got wrong:* The initial guest form (`guest.html` / `guest.js`) only accepted a single `photo` file and displayed a passive `<p class="consent">` disclaimer without requiring the visitor's explicit consent before submitting.
   - *How it was noticed:* Reviewing `guest.html` against the requirements ("name and photos" + "Privacy and consent, since photos of people are displayed publicly") showed that multiple photos were impossible and consent wasn't enforced on the server.
   - *How it was fixed:* Added a `visit_photos` table, updated `api_visit()` to accept up to 5 photos (`photos` list) and require `consent=1` (returning HTTP `400` otherwise), and updated `guest.html`/`guest.js` with multi-photo thumbnails, removal buttons, and a required consent checkbox.

5. **Mistake #3 — Missing `qrcode` Dependency in Local Environment & Test Coverage Gaps**
   - *What the AI got wrong:* The initial `tests/test_flow.py` only tested single-photo happy paths and did not verify multi-photo uploads, returning-visitor playback, consent rejection, `slide_seconds`, or concurrent uploads. Additionally, `qrcode` was missing in the local Python environment.
   - *How it was noticed:* Running `python tests/test_flow.py` initially failed with `ModuleNotFoundError: No module named 'qrcode'`, and auditing `test_flow.py` showed missing coverage for the new requirements.
   - *How it was fixed:* Installed `qrcode[pil]`, added 13 new automated checks (including a `ThreadPoolExecutor` concurrency test), and verified all 73 checks pass.

6. **Repository & Documentation Packaging**
   - *Prompt:* Add `.gitignore`, `.env.example`, `ASSUMPTIONS.md`, `ARCHITECTURE.md`, and `AI_LOG.md` with meaningful incremental commits, and publish as a public GitHub repository.
   - *Outcome:* Created all required artifacts, verified no secrets or `data/` files are tracked, and published the repository.
