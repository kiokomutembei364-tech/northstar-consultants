# NorthStar Procurement Consultants — Deployment Guide

Your full-stack site is ready. It's a **Python FastAPI backend + JavaScript frontend** with SQLite, dual-portal auth (customer / employee), and an enquiry management system.

## What's built

**Frontend** (`public/`) — plain HTML/CSS/JS, no build step:
- `/` — Home (hero, compass, stats, services, founder, process, sectors, CTA)
- `/services` — Six service lines, engagement models, FAQ
- `/about` — Founder profile (Goodluck Mutembei), principles, 30-day timeline
- `/contact` — Contact form (posts to `/api/enquiries`)
- `/privacy`, `/terms` — Legal pages
- `/login`, `/register` — Dual-portal auth (email **or** phone, any country, min 6-char password)
- `/dashboard/customer` — Track your enquiries
- `/dashboard/employee` — Manage & update enquiry status
- `/admin` — Legacy Basic-auth admin (superuser)

**Backend** (`app.py`) — FastAPI + SQLite:
- `POST /api/auth/register` — email or phone + password (min 6 chars)
- `POST /api/auth/login` — signed HttpOnly session cookie (7 days)
- `GET /api/auth/me`, `POST /api/auth/logout`
- `POST /api/enquiries` — contact form (rate-limited, honeypot)
- `GET /api/enquiries`, `GET /api/summary`, `PATCH /api/enquiries/{id}` — staff dashboard
- Rate limiting, CSP headers, SQL injection-safe queries

**Company contact** (everywhere): `northstarconsultantske@gmail.com` · `+254 701 076 202`

## Local testing (already running)

The server is running on your machine at **http://127.0.0.1:8000**.

To restart it yourself:

```powershell
cd "C:\Users\admin\Documents\Default Project\northstar-app"
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```

For development with a custom admin password:

```powershell
cd "C:\Users\admin\Documents\Default Project\northstar-app"
copy .env.example .env
# edit .env with your chosen ADMIN_PASSWORD
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000 --env-file .env
```

## Hosting — Option A: Render (free, recommended)

`render.yaml` is already configured. This is the easiest path — Render detects Python, installs `requirements.txt`, and runs the `startCommand`.

1. Push the `northstar-app` folder to a GitHub repository (e.g. `northstar-consultants`).
2. Go to **https://render.com** → sign up / log in → **New → Web Service**.
3. Connect your GitHub and select the `northstar-consultants` repo.
4. Render will auto-detect `render.yaml`. Click **Advanced → Add Environment Variable**:
   - `ADMIN_USER` = `admin`
   - `ADMIN_PASSWORD` = (choose a strong password)
   - `SESSION_SECRET` = (choose a random string)
   - `ENV` = `production`
   - `IP_SALT` = (choose a random string)
   - `EMPLOYEE_INVITE_CODE` = (the code you give staff so they can register as employees)
5. Click **Create Web Service**.

Your site will be live at something like `https://northstar-consultants.onrender.com`.

The free tier spins down after inactivity (first request takes ~30s to wake up).

> **Important — free tier storage.** Render's free web services have an
> **ephemeral filesystem**: `data/northstar.db` (accounts and enquiries) is
> wiped whenever the service restarts or redeploys. The marketing pages and the
> portals work, but sign-ups do not survive a restart. For durable data, either
> attach a paid Render disk, or move to PostgreSQL and replace the SQLite
> `connect()` helper in `app.py`.

## Hosting — Option B: Netlify (backend via serverless functions)

The static frontend works on Netlify Drop, but the FastAPI backend needs a server. For a pure static + serverless option you'd need to rewrite the API as Netlify functions. Render (Option A) is simpler for this stack.

## Hosting — Option C: Any Python host (Railway, Fly.io, PythonAnywhere, VPS)

The app is a standard FastAPI app. Deploy `app.py` with:

```bash
pip install -r requirements.txt
uvicorn app:app --host 0.0.0.0 --port $PORT
```

Set these environment variables on your host:
- `ENV=production`
- `ADMIN_USER=admin`
- `ADMIN_PASSWORD=<strong-password>`
- `SESSION_SECRET=<random-string>`
- `IP_SALT=<random-string>`
- `EMPLOYEE_INVITE_CODE=<staff-invite-code>` (employee sign-up is refused when unset)
- `DATA_DIR` (optional — where SQLite lives; defaults to `./data`)

## Admin access

- **Dashboard** (`/dashboard/employee`) — sign in as an `employee` user to view and update enquiry statuses.
- **Employee sign-up** — the register page asks for the `EMPLOYEE_INVITE_CODE`; customers can sign up freely.
- **Legacy admin** (`/admin`) — Basic auth with `ADMIN_USER` / `ADMIN_PASSWORD` from your env.

## File structure (what to deploy)

The GitHub repo for this project keeps the site files **flat at the repository
root** (`index.html`, `styles.css`, `main.js`, `app.py`, …), because that is how
they were uploaded. `app.py` therefore serves static files from its own folder
(`PUBLIC_DIR = BASE_DIR`), and the HTML links to `styles.css` / `main.js`
directly. Locally the same files also exist under `public/` with an
`assets/css` + `assets/js` layout; `tests/build_flat.py` regenerates the flat
copy (`deploy-flat/`) from `public/` whenever you change the site.

```
northstar-app/
├── app.py                 # FastAPI backend
├── requirements.txt       # Python dependencies
├── render.yaml            # Render deployment config
├── Procfile               # Alternative process file
├── .env.example           # Copy to .env and edit
├── .gitignore
├── deploy-flat/           # Flat copy that matches the GitHub repo (generated)
│   ├── index.html  services.html  about.html  contact.html
│   ├── privacy.html  terms.html  login.html  register.html
│   ├── customer-dashboard.html  employee-dashboard.html
│   ├── styles.css
│   ├── nav.js  boot.js  main.js  auth.js  forms.js
│   ├── contact.js  customer-dashboard.js  employee-dashboard.js
│   └── app.py
├── public/                # Source layout with assets/css + assets/js
└── data/                  # SQLite database (created automatically)
```

## Database

SQLite is used (`data/northstar.db`). It's created automatically on first start.

- **Local / VPS / paid Render disk:** the file persists between restarts.
- **Render free tier:** the filesystem is ephemeral, so `data/northstar.db` is
  recreated empty on every restart or redeploy. For durable production data,
  attach a paid disk or move to PostgreSQL by replacing the `connect()`
  function in `app.py`.

## Support email

All mail links use **northstarconsultantske@gmail.com**. The contact form stores enquiries in the dashboard; email is the human-readable contact address. Configure actual mail delivery (e.g. SendGrid, Mailgun, or your host's SMTP) if you want form submissions to arrive in an inbox too.
