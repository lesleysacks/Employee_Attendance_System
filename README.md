# Factory Attendance

A small Django proof of concept that will support factory employee attendance
workflows. Issue #1 provides the project foundation, shared Bootstrap templates,
supervisor authentication, and a health check. Employee and attendance domain
models are intentionally deferred.

## Requirements

- Python 3.12+
- SQLite (included with Python)

## Setup

From the repository root:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

On Windows PowerShell, activate the environment with:

```powershell
.\.venv\Scripts\Activate.ps1
Copy-Item .env.example .env
```

Open <http://127.0.0.1:8000/>. Supervisors can sign in at
<http://127.0.0.1:8000/accounts/login/> and the JSON health check is available
at <http://127.0.0.1:8000/health/>.

## Environment variables

| Variable | Purpose | Development default |
| --- | --- | --- |
| `SECRET_KEY` | Django cryptographic signing key | Clearly marked development-only fallback |
| `DEBUG` | Enables Django debug mode | `True` |
| `ALLOWED_HOSTS` | Comma-separated host names | `localhost,127.0.0.1` |

Never use the fallback secret key in a shared, staging, or production
environment. Generate a unique value and store it in `.env`, which Git ignores.

## Useful checks

```bash
python manage.py check
python manage.py migrate
```
