"""End-to-end test of the whole guest -> TV -> admin flow. Run: python tests/test_flow.py"""
import io
import os
import re
import sqlite3
import sys
import tempfile
import time

TMP = tempfile.mkdtemp(prefix="houseguard-test-")
os.environ["DATA_DIR"] = TMP
os.environ["ADMIN_PASSWORD"] = "test-pass"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from PIL import Image  # noqa: E402

import app as hg  # noqa: E402

app = hg.app
app.config["RATE_IP_MAX"] = 1000
passed = []


def check(name, cond, extra=""):
    if not cond:
        print("FAIL:", name, extra)
        sys.exit(1)
    passed.append(name)
    print("ok  ", name)


def jpeg_bytes(size=(300, 200), exif=False):
    img = Image.new("RGB", size, (200, 80, 80))
    buf = io.BytesIO()
    if exif:
        ex = Image.Exif()
        ex[0x010F] = "TestCam"          # Make
        ex[0x8825] = {1: "N", 2: (23.0, 1.0, 1.0)}  # GPS block
        img.save(buf, "JPEG", exif=ex.tobytes())
    else:
        img.save(buf, "JPEG")
    buf.seek(0)
    return buf


c = app.test_client()
admin = app.test_client()


def submit(token, phone, name, photo=None, client=c, consent="1", photos=None):
    data = {"token": token, "phone": phone, "name": name}
    if consent is not None:
        data["consent"] = consent
    if photos is not None:
        data["photos"] = [(p, "p%d.jpg" % idx) for idx, p in enumerate(photos)]
    elif photo is not False:
        data["photo"] = (photo or jpeg_bytes(), "p.jpg")
    return client.post("/api/visit", data=data, content_type="multipart/form-data")


def jget(client, url):
    r = client.get(url)
    return r, (r.get_json(silent=True) or {})


def jpost(client, url, body):
    return client.post(url, json=body)


# ---- admin access control ----
check("admin API requires login", admin.get("/api/admin/visits").status_code == 401)
check("admin QR requires login", admin.get("/admin/qr.png").status_code == 401)
r = admin.post("/admin/login", data={"password": "wrong"})
check("wrong password rejected", r.status_code == 401)
r = admin.post("/admin/login", data={"password": "test-pass"})
check("correct password accepted", r.status_code == 302)
check("admin page loads", admin.get("/admin").status_code == 200)
check("admin POST needs JSON", admin.post("/api/admin/qr/regenerate", data="x").status_code == 415)

# ---- settings, QR, display keys ----
r, s = jget(admin, "/api/admin/settings")
token = s["guest_url"].rsplit("/", 1)[1]
keys = [re.search(r"key=(\w+)", d["url"]).group(1) for d in s["displays"]]
check("3 floors configured", len(keys) == 3 and len(set(keys)) == 3)
check("QR png served", admin.get("/admin/qr.png").data[:8] == b"\x89PNG\r\n\x1a\n")
check("local address warning on localhost", s["local_only"] is True)

# ---- guest page and validation ----
check("guest page loads with valid token", c.get("/g/" + token).status_code == 200)
check("guest page rejects bad token", c.get("/g/nope").status_code == 403)
check("bad token on submit", submit("nope", "9876543210", "Asha").status_code == 403)
check("bad phone rejected", submit(token, "12345", "Asha").status_code == 400)
check("short name rejected", submit(token, "9876543210", "A").status_code == 400)
check("missing photo rejected", submit(token, "9876543210", "Asha", photo=False).status_code == 400)
check("missing consent rejected", submit(token, "9876543210", "Asha", consent=None).status_code == 400)
check("unchecked consent rejected", submit(token, "9876543210", "Asha", consent="0").status_code == 400)
check("too many photos rejected", submit(token, "9876543210", "Asha", photos=[jpeg_bytes() for _ in range(6)]).status_code == 400)
r = c.post("/api/visit", data={"token": token, "phone": "9876543210", "name": "Asha",
                               "consent": "1",
                               "photo": (io.BytesIO(b"not an image"), "x.jpg")},
           content_type="multipart/form-data")
check("non-image rejected", r.status_code == 400)

# ---- TV shows nothing until someone submits ----
r, d = jget(c, "/api/display/1?key=" + keys[0])
check("TV empty before any visit", r.status_code == 200 and d["visits"] == [])
check("display page blank without key", c.get("/display/1").status_code == 403)
check("display page blank with wrong key", c.get("/display/1?key=bad").status_code == 403)
check("floor 1 key does not open floor 2", c.get("/display/2?key=" + keys[0]).status_code == 403)
check("display page loads with key", c.get("/display/1?key=" + keys[0]).status_code == 200)

# ---- happy path: guest submits multiple photos, all 3 TVs show them ----
check("valid multi-photo submit ok", submit(token, "+91 98765 43210", "Asha Patel", photos=[jpeg_bytes(), jpeg_bytes()]).status_code == 200)
for i, k in enumerate(keys, start=1):
    r, d = jget(c, "/api/display/%d?key=%s" % (i, k))
    check("floor %d TV shows the guest" % i, len(d["visits"]) == 1 and d["visits"][0]["name"] == "Asha Patel")
    check("floor %d TV includes both photos" % i, len(d["visits"][0]["photos"]) == 2 and d["visits"][0]["returning"] is False)
photo_url = d["visits"][0]["photo"]
check("photo loads with display key", c.get(photo_url).status_code == 200)
check("photo blocked without key", c.get(photo_url.split("?")[0]).status_code == 403)
check("photo loads for admin session", admin.get(photo_url.split("?")[0]).status_code == 200)

# ---- admin sees it, approves, TVs clear ----
r, d = jget(admin, "/api/admin/visits?status=pending")
check("admin sees pending visit", len(d["visits"]) == 1 and d["visits"][0]["phone"] == "9876543210")
vid = d["visits"][0]["id"]
check("approve works", jpost(admin, "/api/admin/visits/%d/decide" % vid, {"action": "approve"}).status_code == 200)
r, d = jget(c, "/api/display/1?key=" + keys[0])
check("TV clears after approve", d["visits"] == [])

# ---- returning visitor: slideshow plays new photo + previous photos ----
check("returning visitor submit ok", submit(token, "9876543210", "Asha Patel").status_code == 200)
r, d = jget(c, "/api/display/1?key=" + keys[0])
check("returning visitor flagged", len(d["visits"]) == 1 and d["visits"][0]["returning"] is True)
slides = d["visits"][0]["photos"]
check("returning visitor has new + previous photos", len(slides) == 3 and slides[0]["is_previous"] is False and slides[1]["is_previous"] is True)
ret_vid = d["visits"][0]["id"]
check("approve returning visit", jpost(admin, "/api/admin/visits/%d/decide" % ret_vid, {"action": "approve"}).status_code == 200)
check("cannot decide twice", jpost(admin, "/api/admin/visits/%d/decide" % vid, {"action": "deny"}).status_code == 409)
r, d = jget(admin, "/api/admin/visitors")
check("approved visitor not blocked", d["visitors"][0]["blocked"] is False)

# ---- multiple guests + deny = block ----
submit(token, "9123456780", "Ravi")
time.sleep(1.1)
submit(token, "9988776655", "Meena")
r, d = jget(c, "/api/display/2?key=" + keys[1])
check("two guests queued oldest first", [v["name"] for v in d["visits"]] == ["Ravi", "Meena"])
ravi = [v for v in jget(admin, "/api/admin/visits?status=pending")[1]["visits"] if v["name"] == "Ravi"][0]
check("deny works", jpost(admin, "/api/admin/visits/%d/decide" % ravi["id"], {"action": "deny"}).status_code == 200)
r, d = jget(c, "/api/display/2?key=" + keys[1])
check("denied guest leaves TV, other stays", [v["name"] for v in d["visits"]] == ["Meena"])
vis = jget(admin, "/api/admin/visitors")[1]["visitors"]
ravi_p = [p for p in vis if p["phone"] == "9123456780"][0]
check("deny blocks the phone number", ravi_p["blocked"] is True)

# ---- blocked number: friendly response, never on the TV ----
check("blocked submit looks normal to guest", submit(token, "9123456780", "Ravi Again").status_code == 200)
r, d = jget(c, "/api/display/1?key=" + keys[0])
check("blocked guest never reaches TV", all(v["name"] != "Ravi Again" for v in d["visits"]))
hist = jget(admin, "/api/admin/visits?status=blocked")[1]["visits"]
check("blocked attempt logged for admin", len(hist) == 1 and hist[0]["name"] == "Ravi Again")

# ---- unblock restores access ----
check("unblock works", jpost(admin, "/api/admin/visitors/%d/block" % ravi_p["id"], {"blocked": False}).status_code == 200)
time.sleep(0.1)
submit(token, "9123456780", "Ravi Back")
r, d = jget(c, "/api/display/1?key=" + keys[0])
check("unblocked guest shows on TV again", "Ravi Back" in [v["name"] for v in d["visits"]])

# ---- expiry & slide duration ----
check("expiry setting validated", jpost(admin, "/api/admin/settings", {"expiry_minutes": 0}).status_code == 400)
check("slide_seconds validated", jpost(admin, "/api/admin/settings", {"slide_seconds": 1}).status_code == 400)
check("expiry and slide_seconds saved", jpost(admin, "/api/admin/settings", {"expiry_minutes": 5, "slide_seconds": 5}).status_code == 200)
r, d = jget(c, "/api/display/1?key=" + keys[0])
check("display receives slide_seconds", d["slide_seconds"] == 5)
conn = sqlite3.connect(hg.DB_PATH)
conn.execute("UPDATE visits SET expires_at = ? WHERE status='pending'", (int(time.time()) - 5,))
conn.commit()
conn.close()
r, d = jget(c, "/api/display/1?key=" + keys[0])
check("expired guests leave the TV", d["visits"] == [])
check("expired status recorded", len(jget(admin, "/api/admin/visits?status=expired")[1]["visits"]) >= 2)

# ---- photo handling ----
before = set(os.listdir(hg.UPLOAD_DIR))
submit(token, "9000011111", "Exif Test", photo=jpeg_bytes((3000, 2000), exif=True))
new = (set(os.listdir(hg.UPLOAD_DIR)) - before).pop()
saved = Image.open(os.path.join(hg.UPLOAD_DIR, new))
check("large photo resized", max(saved.size) <= 1280, str(saved.size))
check("EXIF/GPS stripped", len(saved.getexif()) == 0)

# ---- retention cleanup ----
conn = sqlite3.connect(hg.DB_PATH)
conn.execute("UPDATE visits SET created_at = ? WHERE id = (SELECT MIN(id) FROM visits)",
             (int(time.time()) - 30 * 86400,))
conn.commit()
conn.close()
check("cleanup deletes old photos", hg.cleanup_once() == 1)

# ---- QR regeneration ----
check("regenerate QR", jpost(admin, "/api/admin/qr/regenerate", {}).status_code == 200)
check("old QR token stops working", submit(token, "9000022222", "Old Qr").status_code == 403)

# ---- rate limiting ----
new_token = jget(admin, "/api/admin/settings")[1]["guest_url"].rsplit("/", 1)[1]
hg.limiter.reset()
app.config["RATE_IP_MAX"] = 3
codes = [submit(new_token, "90000%05d" % n, "Spam %d" % n).status_code for n in range(5)]
check("per-IP rate limit kicks in", codes[:3] == [200, 200, 200] and codes[3:] == [429, 429], str(codes))
hg.limiter.reset()
app.config["RATE_IP_MAX"] = 1000
codes = [submit(new_token, "9555555555", "Same Phone").status_code for _ in range(5)]
check("per-phone rate limit kicks in", codes[:3] == [200, 200, 200] and codes[3] == 429, str(codes))

# ---- concurrent uploads ----
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
hg.limiter.reset()
app.config["RATE_IP_MAX"] = 1000
def _conc_submit(idx):
    cl = app.test_client()
    return submit(new_token, "91111%05d" % idx, "Concurrent %d" % idx, client=cl).status_code
with ThreadPoolExecutor(max_workers=6) as pool:
    conc_codes = list(pool.map(_conc_submit, range(6)))
check("concurrent uploads all succeed", conc_codes == [200] * 6, str(conc_codes))

# ---- display JS is plain ES5-style ----
js = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "static", "display.js")).read()
code_only = re.sub(r"/\*.*?\*/|//[^\n]*", "", js, flags=re.S)
for bad in (r"=>", r"\blet\b", r"\bconst\b", r"`", r"\bfetch\(", r"\bPromise\b", r"\bclass\b"):
    check("display.js has no %s" % bad, not re.search(bad, code_only))

print("\nAll %d checks passed." % len(passed))
