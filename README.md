# Factory Attendance

A Django proof of concept for factory employee attendance. It includes employee
management, factory QR entry, PIN verification, attendance clocking, audit
events, supervisor reporting, and a repeatable demonstration dataset.

This application is intended for a local management demonstration. It is not
production-ready.

## Quick start

Python 3.12 or later and SQLite are required.

```text
python -m venv .venv
activate the environment
python -m pip install -r requirements.txt
copy .env.example to .env
python manage.py migrate
python manage.py seed_demo_data
python manage.py runserver
```

Activate the environment on Windows PowerShell with:

```powershell
.\.venv\Scripts\Activate.ps1
Copy-Item .env.example .env
```

On macOS or Linux, use:

```bash
source .venv/bin/activate
cp .env.example .env
```

The seed command prints the current QR page and employee-entry URLs. Run it
again safely at any time; existing demo records are reused. For phone testing,
set `DEMO_BASE_URL` to an address the phone can reach, such as
`http://192.168.1.102:8000`.

## Demo URLs

The paths below are relative to the configured demo base URL:

| Page | Path |
| --- | --- |
| Homepage and dashboard | `/` |
| Supervisor login | `/accounts/login/` |
| Employees | `/employees/` |
| Attendance register | `/dashboard/register/` |
| Django admin | `/admin/` |
| Factory QR management | `/admin/core/factoryaccesstoken/` |
| Factory QR page | Printed by `seed_demo_data` |
| Employee QR entry | Printed by `seed_demo_data` |

The JSON health check is available at `/health/`.

`DEMO_BASE_URL` controls seed-command URLs and QR targets. When it is unset,
web views derive absolute URLs from the incoming request so QR codes use the
host that opened the page. The request-less seed command uses localhost only as
its final development fallback. When using a LAN IP, add that IP to
`ALLOWED_HOSTS` as well.

## Demo credentials

The local defaults are:

- Supervisor username: `supervisor`
- Supervisor password: `DemoPass123!`
- Employee codes: `EMP001` through `EMP010`
- Shared temporary employee PIN: `1234`

The demo supervisor has local admin access so the QR-token management page can
be demonstrated. These credentials are deliberately convenient and unsafe for
production.

Override them before seeding by setting:

```text
DEMO_SUPERVISOR_USERNAME=another_username
DEMO_SUPERVISOR_PASSWORD=another_password
DEMO_EMPLOYEE_PIN=9876
DEMO_BASE_URL=http://192.168.1.102:8000
```

The PIN override must be exactly four numeric digits. Employee PINs are hashed
with Django's configured password hasher; raw PINs are never stored. Employee
Django users have unusable passwords and cannot use the supervisor login.

An ordinary rerun does not overwrite a supervisor password changed after the
first seed. Apply the configured password explicitly with:

```text
python manage.py seed_demo_data --reset-supervisor-password
```

## Demo data and reset

Create or refresh the demo dataset with:

```text
python manage.py seed_demo_data
```

Reset and immediately recreate it with fresh attendance scenarios and a newly
valid QR token:

```text
python manage.py seed_demo_data --reset
```

The reset scope is identified by:

- factory-site code `DMF01` and exact demo name;
- employee codes `EMP001`–`EMP010` paired with `demo_emp001`–`demo_emp010`
  Django usernames and the demo site;
- supervisor name/email marker `Demo Supervisor` / `supervisor@demo.invalid`;
- deterministic demo access-token UUID;
- attendance audit notes beginning with `[DEMO_SEED_V1]`.

Reset deletes attendance belonging to the positively identified demo employees,
including actions performed during rehearsal. It never selects employees by
code alone. Departments, shifts, and the site are removed only when nothing
outside the demo depends on them; otherwise they are retained and reused.

## Demonstration flow

1. Start the server.
2. Log in as supervisor.
3. Show employee management.
4. Show the factory QR page.
5. Open the employee QR entry URL on a phone.
6. Verify an employee with code and PIN. Use `EMP006` or `EMP007`, which start
   without attendance.
7. Clock in.
8. Start break.
9. End break.
10. Clock out.
11. Return to the supervisor dashboard.
12. Show the updated register.
13. Show late, incomplete, and needs-review scenarios. The older scenarios use
    dates printed relative to the seed date.
14. Export the CSV.

For the cleanest rehearsal, run `python manage.py seed_demo_data --reset`
immediately before starting the server.

## Useful checks

```text
python manage.py makemigrations --check
python manage.py check
python manage.py test core
python manage.py test employees
python manage.py test attendance
python manage.py test dashboard
```

## Limitations

- This is a proof of concept, not production-ready.
- QR links can be shared until expiry.
- Session-based brute-force protection is bypassable with a new browser session.
- SQLite has limited concurrency.
- There is no payroll integration.
- There is no leave or overtime management.
- There is no biometric verification.
- There is no GPS or factory Wi-Fi enforcement.
- There is no centralized rate limiting.
- Stale attendance sessions are not closed automatically.
- A privacy and POPIA review is still required.
- Production deployment, monitoring, backups, and disaster recovery are not
  implemented.

Never use the development secret key, demo credentials, or SQLite database in a
shared or production environment.
