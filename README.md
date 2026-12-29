# Multi-Biometric Identity Verification System

A complete biometric authentication system with face recognition, fingerprint simulation, secure user management, attendance tracking, and an admin dashboard.

## Technology Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python FastAPI |
| Database | SQLite (via SQLAlchemy ORM) |
| Face Recognition | OpenCV (Haar detection + normalized ROI fallback), optional DeepFace (FaceNet) |
| Fingerprint | Simulated SHA-256 + shingle overlap matching |
| Frontend | HTML5 + CSS3 + Vanilla JavaScript |
| Authentication | JWT (python-jose) |
| Password Hashing | bcrypt |
| Biometric Encryption | Fernet (AES-128-CBC + HMAC-SHA256) |

## System Architecture

```
┌─────────────┐     ┌──────────────┐     ┌─────────────┐
│  Frontend   │────▶│  FastAPI     │────▶│  SQLite DB  │
│ (HTML/CSS/  │     │  Backend     │     │             │
│  JS)        │◀────│  (REST API)  │◀────│  (SQLAlchemy)│
└─────────────┘     └──────┬───────┘     └─────────────┘
                           │
                    ┌──────┴───────┐
                    │  AI Modules  │
                    ├──────────────┤
                    │ • OpenCV     │
                    │ • DeepFace   │
                    │ • Fingerprint│
                    └──────────────┘
```

## Project Structure

```
multi-biometric-system/
├── backend/
│   ├── main.py                    # FastAPI application & all API endpoints
│   ├── database.py                # Database connection & session management
│   ├── models.py                  # SQLAlchemy ORM models
│   ├── schemas.py                 # Pydantic request/response schemas
│   ├── auth.py                    # JWT, password hashing, auth dependencies
│   ├── secrets_manager.py         # Env-or-generated persisted secret management
│   ├── encryption.py              # Fernet-based biometric template encryption
│   ├── face_recognition_module.py # Face detection + DeepFace/fallback embeddings
│   ├── fingerprint_module.py      # Simulated fingerprint extraction & matching
│   ├── attendance.py              # Attendance tracking logic (UTC-based)
│   ├── seed.py                    # Database seeding script
│   └── requirements.txt           # Python dependencies
├── frontend/
│   ├── index.html                 # Login page (password/face/fingerprint)
│   ├── register.html              # User registration with optional biometrics
│   ├── dashboard.html             # User dashboard with profile & attendance
│   ├── admin.html                 # Admin panel with user management
│   ├── css/
│   │   └── style.css              # Complete dark-themed UI styles
│   └── js/
│       ├── api.js                 # API client with JWT handling & HTML escaping
│       ├── auth.js                # Login/registration/dashboard UI logic
│       └── admin.js               # Admin panel functionality
├── tests/
│   ├── conftest.py                # Isolated temp DB + secrets test fixtures
│   ├── test_api.py                # Core API flow tests (TestClient, no live server)
│   ├── test_regressions.py        # Security & bug regression tests
│   └── test_frontend.py           # Frontend JS tests (Node vm) & static checks
├── requirements-dev.txt           # Dev/test dependencies (includes backend reqs)
├── schema.sql                     # Database schema reference
├── run.py                         # Cross-platform startup script
├── run.bat                        # Windows startup script
└── README.md                      # This file
```

## Installation & Setup

### Prerequisites

- Python 3.10 or higher (for development/tests; 3.8+ syntax-compatible with `python-jose`/Pydantic v2)
- Webcam (optional, for face recognition)
- Node.js (optional, only needed for running `tests/test_frontend.py`)

### Step 1: Clone and navigate

```bash
cd multi-biometric-system
```

### Step 2: Run the startup script

**Windows:**
```bash
run.bat
```

**macOS/Linux or cross-platform:**
```bash
python run.py
```

By default the server binds to `127.0.0.1:8000` (loopback only). Set `HOST=0.0.0.0` if you intentionally want to expose it on the network. Auto-reload is **off** by default (enable only in development with `RELOAD=1`).

### Step 3: Access the system

Open your browser to: **http://127.0.0.1:8000/static/index.html**

Serving the frontend from `/static/` on the same origin avoids CORS issues and works with browser camera security rules on localhost.

### Manual Setup (alternative)

```bash
cd backend
pip install -r requirements.txt
python seed.py
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

## Configuration (Environment Variables)

| Variable | Default | Purpose |
|----------|---------|---------|
| `SECRET_KEY` | Auto-generated & persisted | HMAC key for signing JWTs |
| `MASTER_KEY` | Auto-generated & persisted | Master passphrase for Fernet key derivation |
| `ENCRYPTION_SALT` | Auto-generated & persisted | PBKDF2 salt for Fernet key derivation |
| `DATA_DIR` | `backend/data` | Directory for SQLite DB and persisted secret files (`.jwt_secret`, `.master_key`, `.encryption_salt`) |
| `DATABASE_URL` | `sqlite:///<DATA_DIR>/biometric_system.db` | SQLAlchemy database URL |
| `ALLOWED_ORIGINS` | `http://localhost:8000,http://127.0.0.1:8000` | Comma-separated allowed CORS origins |
| `HOST` | `127.0.0.1` | Server bind address (`run.py`, `run.bat`, `python main.py`) |
| `PORT` | `8000` | Server port |
| `RELOAD` | Off (`0`) | Set `1`/`true` to enable uvicorn `--reload` (development only) |

> **Secrets & data persistence:** When `SECRET_KEY`, `MASTER_KEY`, or `ENCRYPTION_SALT` are not set in the environment, random values are generated on first run and saved in `DATA_DIR` (which is gitignored, with `0600` permissions on POSIX systems). **Back up `DATA_DIR` (or your env secrets) — biometric templates encrypted with the derived key cannot be decrypted if `MASTER_KEY`/`ENCRYPTION_SALT` are lost.** In production, set these via a secret manager and change all default account passwords.

## Default Credentials

Created by `python seed.py` for local evaluation:

| Role | Username | Password |
|------|----------|----------|
| Admin | admin | admin123 |
| Student | student1 | student123 |
| Student | student2 | student123 |

**Change these before any real deployment.** Public registration via `POST /api/register` (and the signup form) always creates `student` accounts — any `role` field in the request body is ignored. Only an existing admin can promote a user via `PUT /admin/users/{id}/role`.

## API Endpoints

### Authentication
- `POST /api/register` - Register new user (always assigned `student` role; returns JWT)
- `POST /api/login` - Login with username/password (401 on wrong credentials, 403 on deactivated account)
- `POST /api/login-face` - Login with face recognition (`biometric_type: "face"`)
- `POST /api/login-fingerprint` - Login with fingerprint code (`biometric_type: "fingerprint"`)

### Biometrics
- `POST /api/register-biometric` - Register/update own face or fingerprint (admin can register for others). Returns **409 Conflict** if the same biometric is already enrolled to another user.
- `GET /api/profile/biometrics` - Get user's registered biometrics

### Profile
- `GET /api/profile` - Get current user profile

### Attendance
- `POST /api/attendance/log` - Record attendance check-in. Allowed `method`: `web_manual`, `face`, `fingerprint`. Allowed `status`: `present`, `late`, `absent` (non-admins can only record `present` for themselves). Timestamps are stored and returned in UTC with timezone offset.
- `GET /api/attendance/my` - Get user's attendance records plus `checked_in_today` (UTC calendar day)

### Admin (all require admin role)
- `GET /admin/users` - List all users
- `GET /admin/users/{id}` - Get user details
- `PUT /admin/users/{id}/toggle-status` - Activate/deactivate user
- `PUT /admin/users/{id}/role` - Change user role (form field `new_role`)
- `DELETE /admin/users/{id}` - Delete user (single transaction with audit log entry)
- `GET /admin/attendance` - View all attendance records (`limit` 1–500)
- `GET /admin/actions` - View admin action log
- `GET /api/attendance/summary?date_str=YYYY-MM-DD` - Attendance summary by status (`total` is the sum of status counts)
- `GET /admin/biometrics/summary` - Total number of registered biometrics
- `GET /admin/settings` - Get matching thresholds (`face_threshold`, `fingerprint_threshold`)
- `PUT /admin/settings` - Update matching thresholds (JSON body; applies immediately and is recorded in the audit log)

## Features

### 1. Face Recognition
- OpenCV Haar cascade for face detection (pinned `opencv-python<5` because OpenCV 5 removed `cv2.CascadeClassifier`)
- With DeepFace installed: FaceNet 128-dimensional embeddings
- Without DeepFace (default): 1024-dimensional mean-centered, L2-normalized descriptor of the largest face's 32×32 grayscale ROI (invariant to linear brightness/contrast shifts; less discriminative than DeepFace)
- Cosine distance matching with configurable threshold (default `0.4`), invalid inputs safely return `(False, 2.0)`

### 2. Fingerprint Authentication (Simulated)
- Input code is canonicalized (trimmed, case-folded, internal whitespace collapsed)
- Identity hash: SHA-256 of canonical code; similarity score: Sørensen–Dice overlap of character 3-gram shingles
- Authentication (`is_match`) requires exact canonical hash equality, preventing codes differing by one character (e.g. `FP-CODE-001` vs `FP-CODE-002`) from cross-authenticating
- Duplicate codes cannot be enrolled to multiple accounts; only active accounts can authenticate

### 3. User Management
- Registration with optional biometric enrollment (failures are surfaced to the user)
- Role-based access control (admin/student) enforced from the database on every request
- Account activation/deactivation (deactivated users cannot log in or use biometrics)
- User deletion with cascading data cleanup and atomic audit logging

### 4. Attendance Tracking
- Daily check-in with duplicate prevention (UTC calendar day)
- Validated method and status values; students cannot forge statuses or other users' records
- UTC timezone-aware timestamps serialized with `+00:00` so browser rendering is timezone-correct

### 5. Security
- Passwords hashed with bcrypt (passwords >72 UTF-8 bytes rejected cleanly at signup and rejected with 401 at login, never HTTP 500)
- Random/persisted JWT signing secret (no hardcoded fallback secret in source code); `sub` claim validated strictly; unknown-user login timing equalized with dummy bcrypt verification
- Fernet encryption for all biometric templates; PBKDF2 key derived once and cached (`lru_cache`) instead of 100,000 iterations per encrypt/decrypt
- SHA-256 hex `template_hash` (replaces Python's randomized `hash()` which changed across processes)
- Raw biometric images never stored in database
- Stored XSS protection in UI rendering (`escapeHtml` on user-controlled fields; safe `textContent` elsewhere)
- Frontend global name collisions fixed: API calls live in `apiLoginWithFace` / `apiLoginWithFingerprint` / `apiRegisterBiometric`, separate from the UI handlers in `auth.js`

## Testing

Tests are self-contained: they run against a temporary SQLite database and temporary `DATA_DIR` (your real database and secrets in `backend/data` are never touched), using FastAPI's `TestClient`. **You do not need a running server on port 8000.**

```bash
pip install -r requirements-dev.txt
python -m pytest tests/ -v
```

`tests/test_frontend.py` executes the real frontend JavaScript files in Node's `vm` sandbox to verify API/UI wiring and XSS escaping (skipped automatically if `node` is not on `PATH`).

## System Modules

### Backend API (`backend/main.py`)
The central FastAPI application that exposes all REST endpoints. Handles request validation, authentication, authorization, and coordinates between modules.

### Face Recognition Module (`backend/face_recognition_module.py`)
Implements face detection using OpenCV's pre-trained Haar cascade classifier and face embedding generation using DeepFace (FaceNet) when available, with an OpenCV grayscale-ROI fallback otherwise. Face matching uses cosine distance on embedding vectors.

### Fingerprint Module (`backend/fingerprint_module.py`)
Simulates fingerprint recognition by generating a deterministic SHA-256 hash and simulated minutiae from the canonical input code, alongside shingle features for similarity scoring. Authentication requires canonical hash equality.

### Encryption Module (`backend/encryption.py`)
Uses `cryptography`'s Fernet implementation to encrypt all biometric templates before storage. The key is derived once per process via PBKDF2 (100,000 iterations) from `MASTER_KEY` and `ENCRYPTION_SALT`.

### Secrets Manager (`backend/secrets_manager.py`)
Resolves secrets from environment variables or creates and reads back randomly generated secrets persisted in `DATA_DIR` using atomic exclusive file creation (`O_CREAT | O_EXCL`).

### Attendance Module (`backend/attendance.py`)
Manages attendance records with UTC-day duplicate check prevention, per-user history, and summary statistics.

## Known Limitations

1. **DeepFace**: DeepFace downloads the FaceNet model (~100MB) on first use. Without DeepFace, the OpenCV fallback is significantly less discriminative and cannot reliably separate visually similar faces in complex real-world conditions — install DeepFace for real face recognition accuracy.
2. **Fingerprint**: The fingerprint module is a **code-based simulation** (typing a code), not a hardware fingerprint scanner. Anyone who knows the code can log in as that user.
3. **Default seed passwords**: `admin/admin123` and `student1/student123` are public demo credentials and must be changed for any non-demo use. Rate limiting / brute-force lockout is not implemented.
4. **Concurrent Users**: SQLite has limited concurrent write capacity, and duplicate-biometric checks are not backed by a database uniqueness constraint (concurrent requests could race). For production, use PostgreSQL with appropriate constraints.
5. **Face Spoofing**: No liveness detection is implemented. The system cannot distinguish between a real face and a photograph.
6. **Camera Access**: HTTPS is required for camera access on non-localhost origins. Use TLS in production (`ALLOWED_ORIGINS` and reverse proxy configuration).
7. **Browser Compatibility**: Camera features require Chrome, Firefox, or Edge.
