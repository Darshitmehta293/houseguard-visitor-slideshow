# System Architecture (`ARCHITECTURE.md`)

## 1. Tech Stack & Rationale

| Layer | Choice | Why |
|---|---|---|
| **Backend** | Python 3 + **Flask 3** | Lightweight, minimal boilerplate, built-in routing/templates/sessions, easy to run with `gunicorn` or `python app.py`. |
| **Database** | **SQLite** (WAL mode) | Zero-configuration single-file database; WAL mode supports concurrent TV polling and simultaneous guest uploads cleanly without an external DB server. |
| **Image Processing** | **Pillow** (`PIL`) | Validates true image payloads, protects against pixel bombs, strips EXIF/GPS metadata, and normalizes orientation/size to JPEG. |
| **QR Generation** | **qrcode** | Generates the door check-in QR PNG directly from `PUBLIC_BASE_URL` and the rotating `qr_token`. |
| **Guest UI** | Vanilla HTML/CSS/JS | Fast mobile load over cellular data, client-side canvas compression before upload, zero build step. |
| **TV Display** | **Strict ES5** + `XMLHttpRequest` polling | Works on older smart TV browsers that lack ES6 (`let`/`const`/`=>`/`fetch`/`Promise`) or drop WebSocket connections. |

## 2. System Architecture Diagram

```mermaid
flowchart LR
    Guest["Guest Phone\n(/g/<qr_token>)"] -->|"POST /api/visit\n(multipart/form-data)"| Flask["Flask App\n(app.py)"]
    Admin["Admin Panel\n(/admin)"] -->|"Approve / Deny / Settings\n(JSON API)"| Flask
    TV1["Floor 1 TV\n(/display/1?key=...)"] -->|"GET /api/display/1\n(polls every 3s)"| Flask
    TV2["Floor N TV\n(/display/N?key=...)"] -->|"GET /api/display/N\n(polls every 3s)"| Flask
    Flask -->|"WAL Reads/Writes"| DB[("SQLite\nhouseguard.db")]
    Flask -->|"Stripped JPEGs"| Disk[("Local Disk\ndata/uploads/")]
```

## 3. Upload & Returning-Visitor Slideshow Sequence

```mermaid
sequenceDiagram
    participant G as Guest Phone
    participant S as Flask Server
    participant DB as SQLite (WAL)
    participant TV as Smart TV Display

    G->>S: POST /api/visit (phone, name, photos[], consent=1)
    S->>S: Validate token, rate limit, consent, Pillow decode & EXIF strip
    S->>DB: Lookup/upsert visitors by normalized phone
    S->>DB: Insert visits + visit_photos rows (status='pending')
    S-->>G: 200 OK {ok: true}

    loop Every 3 seconds
        TV->>S: GET /api/display/1?key=...
        S->>DB: Expire old pending visits; fetch active visits
        S->>DB: Fetch current visit_photos + up to 5 previous visit_photos for visitor_id
        S-->>TV: JSON {now, slide_seconds, visits: [{photos: [...], returning: bool}]}
        TV->>S: GET /photo/<filename>?key=...
        S-->>TV: JPEG image
    end
```

## 4. Data Model

```mermaid
erDiagram
    VISITORS ||--o{ VISITS : has
    VISITS ||--o{ VISIT_PHOTOS : contains

    VISITORS {
        int id PK
        string phone UK "Normalized 10-digit mobile"
        string name
        int blocked "0 or 1"
        int created_at
    }

    VISITS {
        int id PK
        int visitor_id FK
        string name
        string photo "Primary photo filename"
        string status "pending|approved|denied|expired|blocked"
        int created_at
        int expires_at
        int decided_at
        string ip
    }

    VISIT_PHOTOS {
        int id PK
        int visit_id FK
        string photo "Random 32-hex .jpg"
        int created_at
    }

    DISPLAYS {
        int floor PK
        string token
        int last_seen
    }

    SETTINGS {
        string key PK
        string value
    }
```
