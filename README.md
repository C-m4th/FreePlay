# FreePlay — AI-Powered Free PC Game Alert & Broadcasting System

**Course:** TICT3153 Software Engineering, University of Vavuniya  
**Student:** M G C M Fernando (`2022ICTS52`)  
**Showcase:** ICT Expo 5.0 (Final Deadline: 23 December 2026)

FreePlay aggregates limited-time free PC game giveaways exclusively from **official and permitted APIs/feeds**, enriches them using Google Gemini AI (with deterministic fallback templates when AI is unavailable or unconfigured), and broadcasts alerts across a Web Portal and official messaging channels.

---

## Compliance & Hard Constraints

- **Official Data Sources Only:** GamerPower public API, CheapShark API, and configurable official RSS feeds (`feedparser`).
- **Zero Scraping & Zero Unofficial Wrappers:** No HTML scraping (`BeautifulSoup`, `Selenium`, `Playwright`, `Scrapy`) and no unofficial WhatsApp emulators (`baileys`, `whatsapp-web.js`).
- **Mandatory Attribution:** Visible active attribution back to [GamerPower](https://www.gamerpower.com) wherever GamerPower data is displayed.
- **No Auto-Claiming:** Never claims or purchases games on behalf of users; never links to pirated, cracked, or grey-market keys.

---

## Project Structure (Current Phase 1 Foundation)

```text
Free Play/
├── backend/
│   ├── app/
│   │   ├── api/            # REST routers (health.py in Phase 1)
│   │   ├── core/           # config.py, logging.py (secret redaction), db.py, security.py
│   │   ├── models/         # SQLAlchemy 2.x models (Game, Subscriber, BroadcastLog, AICallLog, AuditLog)
│   │   ├── schemas/        # Pydantic v2 schemas
│   │   └── main.py         # FastAPI app factory & lifespan management
│   ├── tests/              # Automated pytest suite
│   ├── .env.example        # Environment configuration template
│   ├── pytest.ini
│   └── requirements.txt    # Exact pinned Python 3.13-compatible versions
├── .gitignore
└── README.md
```

---

## Phase 1 Dependency Rationale (Python 3.13)

| Package | Pinned Version | Why It Is Needed |
| :--- | :--- | :--- |
| `fastapi` | `0.165.1` | Core REST API framework with typed Pydantic v2 validation and OpenAPI docs. |
| `uvicorn` | `0.55.0` | ASGI server to run FastAPI locally and in production. |
| `SQLAlchemy` | `2.1.9` | Parameterized ORM supporting SQLite (default) and MySQL via `DATABASE_URL`. |
| `pydantic` | `2.14.4` | Strict request, response, and AI structured-output schema validation. |
| `pydantic-settings` | `2.16.4` | Typed `.env` configuration loader with startup validation. |
| `python-dotenv` | `1.2.4` | Loads local `.env` files cleanly. |
| `PyJWT` | `2.15.1` | HS256 JSON Web Token creation and verification for Admin endpoints. |
| `pwdlib[argon2]` | `0.4.2` | Argon2id password hashing compatible with Python 3.13 (replaces deprecated `passlib`/`crypt`). |
| `httpx` | `0.29.0` | Powers FastAPI `TestClient` and upcoming async official API polling. |
| `pytest` / `pytest-asyncio` | `9.2.0` / `1.5.0` | Unit, integration, security, and async test execution. |

---

## Clean-Machine Setup (Windows PowerShell)

### 1. Create and Activate the Python 3.13 Virtual Environment
Make sure Python `3.13` is installed (`py -3.13 --version` or full path to `python.exe`):

```powershell
cd backend
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

> If `py -3.13` is not registered with the launcher, replace `py -3.13` with your Python 3.13 executable path (for example, `C:\Users\<USER>\AppData\Local\Python\pythoncore-3.13-64\python.exe -m venv .venv`).

### 2. Configure Environment Variables
Copy `.env.example` to `.env` inside `backend/`:

```powershell
Copy-Item .env.example .env
```

Generate a secure Argon2id admin password hash and JWT secret, then paste them into `backend/.env`:

```powershell
.\.venv\Scripts\python.exe -c "from app.core.security import hash_password; print(hash_password('YourStrongAdminPassword'))"
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
```

*(Leaving `GEMINI_API_KEY` blank is completely safe — FreePlay starts and operates in deterministic template-fallback mode.)*

### 3. Run the Automated Tests

```powershell
.\.venv\Scripts\pytest.exe -v
```

### 4. Start the Backend Server

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Verify the liveness endpoint in another PowerShell window:

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/health"
```
