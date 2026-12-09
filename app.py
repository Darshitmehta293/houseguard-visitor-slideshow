"""HouseGuard - see who is at the door before you open it.

Guests scan a QR code, enter phone, name and a photo. Pending visits appear on
the TV screens (one page per floor); the admin approves or denies from a panel.
Deny blocks that phone number.
"""
import hmac
import io
import ipaddress
import os
import re
import secrets
import sqlite3
import threading
import time
from functools import wraps
from urllib.parse import urlparse

import qrcode
from flask import (Flask, Response, abort, g, jsonify, redirect,
                   render_template, request, send_file, session)
from PIL import Image, ImageOps
from werkzeug.middleware.proxy_fix import ProxyFix

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(BASE_DIR, "data"))
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
DB_PATH = os.path.join(DATA_DIR, "houseguard.db")

NUM_FLOORS = int(os.environ.get("NUM_FLOORS", "3"))
DEFAULT_EXPIRY_MIN = int(os.environ.get("EXPIRY_MINUTES", "10"))
DEFAULT_SLIDE_SEC = int(os.environ.get("SLIDE_SECONDS", "7"))
RETENTION_DAYS = int(os.environ.get("RETENTION_DAYS", "7"))
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
MAX_PHOTOS_PER_VISIT = 5
MAX_PREVIOUS_PHOTOS = 5

Image.MAX_IMAGE_PIXELS = 25_000_000

os.makedirs(UPLOAD_DIR, exist_ok=True)


# --------------------------------------------------------------------------
# Secrets (admin password and session key live in the data folder)
# --------------------------------------------------------------------------
def load_or_create(name, make):
    path = os.path.join(DATA_DIR, name)
    if os.path.exists(path):
        with open(path) as f:
            return f.read().strip(), False
    value = make()
    with open(path, "w") as f:
        f.write(value)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return value, True


SECRET_KEY, _ = load_or_create("secret_key.txt", lambda: secrets.token_hex(32))
if os.environ.get("ADMIN_PASSWORD"):
    ADMIN_PASSWORD, _pw_created = os.environ["ADMIN_PASSWORD"], False
else:
    ADMIN_PASSWORD, _pw_created = load_or_create(
        "admin_password.txt", lambda: secrets.token_urlsafe(9))
    if _pw_created:
        print("=" * 60)
        print("First run: admin password generated: %s" % ADMIN_PASSWORD)
        print("(saved in %s; set ADMIN_PASSWORD to override)" %
              os.path.join(DATA_DIR, "admin_password.txt"))
        print("=" * 60)


# --------------------------------------------------------------------------
# App
# --------------------------------------------------------------------------
app = Flask(__name__)
app.config.update(
    SECRET_KEY=SECRET_KEY,
    MAX_CONTENT_LENGTH=12 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=PUBLIC_BASE_URL.startswith("https://"),
    PERMANENT_SESSION_LIFETIME=12 * 3600,
    SEND_FILE_MAX_AGE_DEFAULT=0,
    RATE_WINDOW=600,        # seconds
    RATE_IP_MAX=8,          # visit submissions per IP per window
    RATE_PHONE_MAX=3,       # visit submissions per phone per window
    RATE_LOGIN_MAX=8,       # admin login attempts per IP per window
)
if os.environ.get("TRUST_PROXY") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

ASSET_VERSION = str(int(time.time()))


@app.context_processor
def inject_version():
    return {"ver": ASSET_VERSION}


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS visitors (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    phone      TEXT UNIQUE NOT NULL,
    name       TEXT NOT NULL,
    blocked    INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS visits (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    visitor_id INTEGER NOT NULL REFERENCES visitors(id),
    name       TEXT NOT NULL,
    photo      TEXT,
    status     TEXT NOT NULL,           -- pending|approved|denied|expired|blocked
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    decided_at INTEGER,
    ip         TEXT
);
CREATE INDEX IF NOT EXISTS idx_visits_status ON visits(status, expires_at);
CREATE INDEX IF NOT EXISTS idx_visits_visitor ON visits(visitor_id);
CREATE TABLE IF NOT EXISTS visit_photos (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    visit_id   INTEGER NOT NULL REFERENCES visits(id) ON DELETE CASCADE,
    photo      TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_visit_photos_visit ON visit_photos(visit_id);
CREATE TABLE IF NOT EXISTS displays (
    floor     INTEGER PRIMARY KEY,
    token     TEXT NOT NULL,
    last_seen INTEGER
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def init_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    for floor in range(1, NUM_FLOORS + 1):
        conn.execute("INSERT OR IGNORE INTO displays(floor, token) VALUES (?, ?)",
                     (floor, secrets.token_hex(12)))
    conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('qr_token', ?)",
                 (secrets.token_urlsafe(12),))
    conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('expiry_minutes', ?)",
                 (str(DEFAULT_EXPIRY_MIN),))
    conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('slide_seconds', ?)",
                 (str(DEFAULT_SLIDE_SEC),))
    conn.execute(
        "INSERT INTO visit_photos(visit_id, photo, created_at) "
        "SELECT v.id, v.photo, v.created_at FROM visits v "
        "WHERE v.photo IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM visit_photos vp WHERE vp.visit_id = v.id)"
    )
    conn.commit()
    conn.close()


init_db()


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def get_setting(key):
    row = get_db().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(key, value):
    db = get_db()
    db.execute("INSERT INTO settings(key, value) VALUES (?, ?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
    db.commit()


def expire_old():
    db = get_db()
    db.execute("UPDATE visits SET status='expired' WHERE status='pending' AND expires_at<=?",
               (int(time.time()),))
    db.commit()


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
class RateLimiter:
    def __init__(self):
        self.hits = {}
        self.lock = threading.Lock()

    def allow(self, key, limit, window):
        now = time.time()
        with self.lock:
            if len(self.hits) > 10000:
                self.hits = {k: v for k, v in self.hits.items()
                             if v and now - v[-1] < window}
            q = [t for t in self.hits.get(key, []) if now - t < window]
            if len(q) >= limit:
                self.hits[key] = q
                return False
            q.append(now)
            self.hits[key] = q
            return True

    def reset(self):
        with self.lock:
            self.hits = {}


limiter = RateLimiter()


def safe_eq(a, b):
    return hmac.compare_digest((a or "").encode("utf-8"), (b or "").encode("utf-8"))


def normalize_phone(raw):
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if re.fullmatch(r"[6-9]\d{9}", digits):
        return digits
    return None


def clean_name(raw):
    name = re.sub(r"\s+", " ", (raw or "")).strip()
    name = re.sub(r"[\x00-\x1f\x7f]", "", name)
    if 2 <= len(name) <= 60:
        return name
    return None


def save_photo(file_storage):
    """Re-encode the upload as a resized JPEG. This also strips EXIF/GPS data."""
    try:
        img = Image.open(file_storage.stream)
        img.load()
        img = ImageOps.exif_transpose(img)
        img = img.convert("RGB")
        if min(img.size) < 40:
            return None
        img.thumbnail((1280, 1280))
    except Exception:
        return None
    name = secrets.token_hex(16) + ".jpg"
    img.save(os.path.join(UPLOAD_DIR, name), "JPEG", quality=82, optimize=True)
    return name


def base_url():
    return PUBLIC_BASE_URL or request.host_url.rstrip("/")


def is_local_address(url):
    host = urlparse(url).hostname or ""
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return False


def display_key_ok(floor, key):
    row = get_db().execute("SELECT token FROM displays WHERE floor=?", (floor,)).fetchone()
    return bool(row) and safe_eq(key, row["token"])


def any_display_key_ok(key):
    if not key:
        return False
    rows = get_db().execute("SELECT token FROM displays").fetchall()
    return any(safe_eq(key, r["token"]) for r in rows)


def client_ip():
    return request.remote_addr or "unknown"


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return jsonify(error="Not logged in"), 401
        if request.method == "POST" and not request.is_json:
            return jsonify(error="JSON required"), 415
        return fn(*args, **kwargs)
    return wrapper


@app.after_request
def security_headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    if request.path.startswith(("/api/", "/admin", "/display")):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.errorhandler(413)
def too_large(_e):
    return jsonify(error="Photo is too large. Please try a smaller one."), 413


# --------------------------------------------------------------------------
# Guest side
# --------------------------------------------------------------------------
@app.get("/")
def index():
    return redirect("/admin")


@app.get("/g/<token>")
def guest_page(token):
    if not safe_eq(token, get_setting("qr_token")):
        return render_template("message.html", title="QR code expired",
                               text="This QR code is no longer valid. "
                                    "Please scan the code at the door again."), 403
    return render_template("guest.html", token=token, retention=RETENTION_DAYS)


@app.post("/api/visit")
def api_visit():
    if not safe_eq(request.form.get("token", ""), get_setting("qr_token")):
        return jsonify(error="This QR code is no longer valid. "
                             "Please scan the code at the door again."), 403

    window = app.config["RATE_WINDOW"]
    if not limiter.allow("ip:" + client_ip(), app.config["RATE_IP_MAX"], window):
        return jsonify(error="Too many attempts. Please wait a few minutes."), 429

    phone = normalize_phone(request.form.get("phone"))
    if not phone:
        return jsonify(error="Please enter a valid 10-digit mobile number."), 400
    name = clean_name(request.form.get("name"))
    if not name:
        return jsonify(error="Please enter your name (2 to 60 characters)."), 400
    consent = (request.form.get("consent") or "").strip().lower()
    if consent not in ("1", "true", "yes", "on"):
        return jsonify(error="Please confirm display consent before submitting."), 400

    uploads = [f for f in request.files.getlist("photos") if f and f.filename]
    if not uploads:
        single = request.files.get("photo")
        if single and single.filename:
            uploads = [single]
    if not uploads:
        return jsonify(error="Please add a photo."), 400
    if len(uploads) > MAX_PHOTOS_PER_VISIT:
        return jsonify(error="You can upload up to %d photos at once." % MAX_PHOTOS_PER_VISIT), 400

    if not limiter.allow("phone:" + phone, app.config["RATE_PHONE_MAX"], window):
        return jsonify(error="Too many attempts. Please wait a few minutes."), 429

    saved_photos = []
    for upload in uploads:
        photo = save_photo(upload)
        if not photo:
            for p in saved_photos:
                try:
                    os.remove(os.path.join(UPLOAD_DIR, p))
                except OSError:
                    pass
            return jsonify(error="We couldn't read that photo. "
                                 "Please take a new one with the camera."), 400
        saved_photos.append(photo)

    db = get_db()
    now = int(time.time())
    row = db.execute("SELECT id, blocked FROM visitors WHERE phone=?", (phone,)).fetchone()
    if row is None:
        cur = db.execute("INSERT INTO visitors(phone, name, created_at) VALUES (?,?,?)",
                         (phone, name, now))
        visitor_id, blocked = cur.lastrowid, 0
    else:
        visitor_id, blocked = row["id"], row["blocked"]
        db.execute("UPDATE visitors SET name=? WHERE id=?", (name, visitor_id))

    # A blocked number gets the same friendly response, but never reaches the TVs.
    status = "blocked" if blocked else "pending"
    expiry = int(get_setting("expiry_minutes") or DEFAULT_EXPIRY_MIN)
    cur = db.execute("INSERT INTO visits(visitor_id, name, photo, status, created_at, expires_at, ip) "
                     "VALUES (?,?,?,?,?,?,?)",
                     (visitor_id, name, saved_photos[0], status, now, now + expiry * 60, client_ip()))
    visit_id = cur.lastrowid
    for p in saved_photos:
        db.execute("INSERT INTO visit_photos(visit_id, photo, created_at) VALUES (?,?,?)",
                   (visit_id, p, now))
    db.commit()
    return jsonify(ok=True, photo_count=len(saved_photos))


# --------------------------------------------------------------------------
# TV display side
# --------------------------------------------------------------------------
@app.get("/display/<int:floor>")
def display_page(floor):
    key = request.args.get("key", "")
    if not display_key_ok(floor, key):
        return Response("", status=403)
    return render_template("display.html", floor=floor, key=key)


@app.get("/api/display/<int:floor>")
def api_display(floor):
    key = request.args.get("key", "")
    if not display_key_ok(floor, key):
        return jsonify(error="forbidden"), 403
    expire_old()
    db = get_db()
    now = int(time.time())
    db.execute("UPDATE displays SET last_seen=? WHERE floor=?", (now, floor))
    db.commit()
    rows = db.execute(
        "SELECT id, visitor_id, name, photo, created_at, expires_at FROM visits "
        "WHERE status='pending' AND expires_at>? AND photo IS NOT NULL "
        "ORDER BY created_at ASC, id ASC", (now,)).fetchall()
    slide_seconds = int(get_setting("slide_seconds") or DEFAULT_SLIDE_SEC)
    visits = []
    for r in rows:
        cur_rows = db.execute(
            "SELECT photo FROM visit_photos WHERE visit_id=? ORDER BY id ASC",
            (r["id"],)).fetchall()
        cur_photos = [p["photo"] for p in cur_rows] or [r["photo"]]
        prev_rows = db.execute(
            "SELECT vp.photo FROM visit_photos vp "
            "JOIN visits v2 ON v2.id = vp.visit_id "
            "WHERE v2.visitor_id=? AND v2.id!=? "
            "AND v2.status IN ('approved', 'expired', 'pending') "
            "ORDER BY v2.created_at DESC, vp.id DESC LIMIT ?",
            (r["visitor_id"], r["id"], MAX_PREVIOUS_PHOTOS)).fetchall()
        prev_photos = [p["photo"] for p in prev_rows]
        photos = [{"url": "/photo/%s?key=%s" % (p, key), "is_previous": False}
                  for p in cur_photos]
        photos.extend({"url": "/photo/%s?key=%s" % (p, key), "is_previous": True}
                      for p in prev_photos)
        visits.append({
            "id": r["id"],
            "name": r["name"],
            "created_at": r["created_at"],
            "expires_at": r["expires_at"],
            "photo": "/photo/%s?key=%s" % (cur_photos[0], key),
            "photos": photos,
            "returning": len(prev_photos) > 0,
        })
    return jsonify(now=now, slide_seconds=slide_seconds, visits=visits)


@app.get("/photo/<name>")
def photo(name):
    if not re.fullmatch(r"[0-9a-f]{32}\.jpg", name):
        abort(404)
    if not (session.get("admin") or any_display_key_ok(request.args.get("key", ""))):
        abort(403)
    path = os.path.join(UPLOAD_DIR, name)
    if not os.path.exists(path):
        abort(404)
    resp = send_file(path, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


# --------------------------------------------------------------------------
# Admin
# --------------------------------------------------------------------------
@app.get("/admin")
def admin_page():
    if not session.get("admin"):
        return render_template("admin_login.html", error=None)
    return render_template("admin.html")


@app.post("/admin/login")
def admin_login():
    if not limiter.allow("login:" + client_ip(), app.config["RATE_LOGIN_MAX"],
                         app.config["RATE_WINDOW"]):
        return render_template("admin_login.html",
                               error="Too many attempts. Try again later."), 429
    if safe_eq(request.form.get("password", ""), ADMIN_PASSWORD):
        session.clear()
        session["admin"] = True
        session.permanent = True
        return redirect("/admin")
    return render_template("admin_login.html", error="Wrong password."), 401


@app.post("/admin/logout")
def admin_logout():
    session.clear()
    return redirect("/admin")


def visit_to_dict(r):
    return {"id": r["id"], "name": r["name"], "phone": r["phone"],
            "status": r["status"], "created_at": r["created_at"],
            "expires_at": r["expires_at"], "decided_at": r["decided_at"],
            "photo": ("/photo/" + r["photo"]) if r["photo"] else None,
            "visitor_id": r["visitor_id"], "blocked": bool(r["blocked"])}


@app.get("/api/admin/visits")
@admin_required
def admin_visits():
    expire_old()
    status = request.args.get("status", "all")
    try:
        limit = max(1, min(500, int(request.args.get("limit", "200"))))
    except ValueError:
        limit = 200
    sql = ("SELECT v.*, p.phone, p.blocked FROM visits v "
           "JOIN visitors p ON p.id = v.visitor_id ")
    args = []
    if status != "all":
        sql += "WHERE v.status=? "
        args.append(status)
    sql += "ORDER BY v.created_at DESC, v.id DESC LIMIT ?"
    args.append(limit)
    rows = get_db().execute(sql, args).fetchall()
    return jsonify(now=int(time.time()), visits=[visit_to_dict(r) for r in rows])


@app.post("/api/admin/visits/<int:vid>/decide")
@admin_required
def admin_decide(vid):
    action = (request.get_json(silent=True) or {}).get("action")
    if action not in ("approve", "deny"):
        return jsonify(error="action must be approve or deny"), 400
    expire_old()
    db = get_db()
    row = db.execute("SELECT * FROM visits WHERE id=?", (vid,)).fetchone()
    if row is None:
        return jsonify(error="Visit not found"), 404
    if row["status"] != "pending":
        return jsonify(error="Already %s" % row["status"]), 409
    now = int(time.time())
    if action == "approve":
        db.execute("UPDATE visits SET status='approved', decided_at=? WHERE id=?", (now, vid))
    else:
        db.execute("UPDATE visits SET status='denied', decided_at=? WHERE id=?", (now, vid))
        db.execute("UPDATE visitors SET blocked=1 WHERE id=?", (row["visitor_id"],))
    db.commit()
    return jsonify(ok=True)


@app.get("/api/admin/visitors")
@admin_required
def admin_visitors():
    rows = get_db().execute(
        "SELECT p.id, p.name, p.phone, p.blocked, p.created_at, "
        "COUNT(v.id) AS visit_count, MAX(v.created_at) AS last_visit "
        "FROM visitors p LEFT JOIN visits v ON v.visitor_id = p.id "
        "GROUP BY p.id ORDER BY last_visit DESC").fetchall()
    return jsonify(visitors=[{
        "id": r["id"], "name": r["name"], "phone": r["phone"],
        "blocked": bool(r["blocked"]), "visit_count": r["visit_count"],
        "last_visit": r["last_visit"], "created_at": r["created_at"]} for r in rows])


@app.post("/api/admin/visitors/<int:pid>/block")
@admin_required
def admin_block(pid):
    blocked = 1 if (request.get_json(silent=True) or {}).get("blocked") else 0
    db = get_db()
    if db.execute("SELECT 1 FROM visitors WHERE id=?", (pid,)).fetchone() is None:
        return jsonify(error="Visitor not found"), 404
    db.execute("UPDATE visitors SET blocked=? WHERE id=?", (blocked, pid))
    db.commit()
    return jsonify(ok=True, blocked=bool(blocked))


def guest_url():
    return "%s/g/%s" % (base_url(), get_setting("qr_token"))


@app.get("/api/admin/settings")
@admin_required
def admin_settings():
    now = int(time.time())
    rows = get_db().execute("SELECT floor, token, last_seen FROM displays ORDER BY floor").fetchall()
    displays = [{"floor": r["floor"],
                 "url": "%s/display/%d?key=%s" % (base_url(), r["floor"], r["token"]),
                 "last_seen": r["last_seen"],
                 "online": bool(r["last_seen"]) and now - r["last_seen"] <= 15} for r in rows]
    return jsonify(guest_url=guest_url(), expiry_minutes=int(get_setting("expiry_minutes")),
                   slide_seconds=int(get_setting("slide_seconds") or DEFAULT_SLIDE_SEC),
                   retention_days=RETENTION_DAYS, displays=displays,
                   local_only=is_local_address(base_url()))


@app.post("/api/admin/settings")
@admin_required
def admin_update_settings():
    body = request.get_json(silent=True) or {}
    if "expiry_minutes" in body:
        try:
            minutes = int(body.get("expiry_minutes"))
        except (TypeError, ValueError):
            return jsonify(error="expiry_minutes must be a number"), 400
        if not 1 <= minutes <= 120:
            return jsonify(error="Choose between 1 and 120 minutes"), 400
        set_setting("expiry_minutes", minutes)
    if "slide_seconds" in body:
        try:
            seconds = int(body.get("slide_seconds"))
        except (TypeError, ValueError):
            return jsonify(error="slide_seconds must be a number"), 400
        if not 2 <= seconds <= 60:
            return jsonify(error="Choose between 2 and 60 seconds"), 400
        set_setting("slide_seconds", seconds)
    return jsonify(ok=True)


@app.post("/api/admin/qr/regenerate")
@admin_required
def admin_regenerate_qr():
    set_setting("qr_token", secrets.token_urlsafe(12))
    return jsonify(ok=True, guest_url=guest_url())


@app.get("/admin/qr.png")
def admin_qr():
    if not session.get("admin"):
        abort(401)
    img = qrcode.make(guest_url(), box_size=12, border=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return send_file(buf, mimetype="image/png")


# --------------------------------------------------------------------------
# Photo retention
# --------------------------------------------------------------------------
def cleanup_once():
    cutoff = int(time.time()) - RETENTION_DAYS * 86400
    conn = sqlite3.connect(DB_PATH, timeout=10)
    try:
        rows = conn.execute("SELECT id, photo FROM visits WHERE photo IS NOT NULL "
                            "AND created_at < ?", (cutoff,)).fetchall()
        for vid, name in rows:
            extra = conn.execute("SELECT photo FROM visit_photos WHERE visit_id=?",
                                 (vid,)).fetchall()
            filenames = {name} | {r[0] for r in extra}
            for fname in filenames:
                try:
                    os.remove(os.path.join(UPLOAD_DIR, fname))
                except FileNotFoundError:
                    pass
            conn.execute("DELETE FROM visit_photos WHERE visit_id=?", (vid,))
            conn.execute("UPDATE visits SET photo=NULL WHERE id=?", (vid,))
        conn.commit()
        return len(rows)
    finally:
        conn.close()


def _cleanup_loop():
    while True:
        try:
            cleanup_once()
        except Exception as exc:  # keep the thread alive
            print("cleanup error:", exc)
        time.sleep(3600)


threading.Thread(target=_cleanup_loop, daemon=True).start()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), debug=False)
