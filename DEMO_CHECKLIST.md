# Factory Attendance Demo Checklist

## Before the demo

- Activate the virtual environment and run `python manage.py migrate`.
- Run `python manage.py seed_demo_data --reset` and keep its URLs visible.
- Run `python manage.py check`.
- Start Django with `python manage.py runserver`.
- Confirm supervisor login using the configured demo credentials.
- Open the dashboard, employees, register, printable QR, and admin pages in tabs.
- Keep `EMP006` and `EMP007` unused for the live clocking flow.
- Charge the phone, connect it to the same reachable network, and increase screen
  brightness for scanning.

## Presentation sequence

1. Log in and show the dashboard summary.
2. Show employee management and the ten fictional employees.
3. Open and print-preview the factory QR.
4. Scan the QR on the phone and verify `EMP006` or `EMP007` with the demo PIN.
5. Clock in, start break, end break, and clock out.
6. Refresh the dashboard and daily register.
7. Show the late, incomplete, duplicate-session, and overnight examples.
8. Open a session audit trail and export the CSV.

## Fallbacks

- If scanning fails, type or send the printed employee-entry URL to the phone.
- If the phone cannot reach the development computer, demonstrate the same URL
  in a private desktop browser window.
- If internet access is unavailable, Bootstrap styling may not load from its CDN;
  the Django workflow still works. Keep screenshots available as a visual backup.
- If data has changed during rehearsal, stop the server, run
  `python manage.py seed_demo_data --reset`, and restart it.

## After the demo

- Stop the development server.
- Treat all exported CSV files as employee data and remove them when no longer
  needed.
- Run `python manage.py seed_demo_data --reset` only if another clean rehearsal
  dataset is required; otherwise archive or remove the local database securely.
