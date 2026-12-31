# ReSeek — integrated Django Lost & Found platform

This build brings the supplied ReSeek visual identity and frontend styling into the Django website, and connects the live pages to the Django backend and Gemini matching pipeline. The old standalone HTML prototype is retained under `frontend/legacy_prototype/` only as a design/source reference; its localStorage demo data and demo matcher are not used by the live site.

## Live website
- `/` — public ReSeek landing page
- `/register/` — real Django account registration
- `/accounts/login/` — real Django sign-in
- `/safety/` and `/disclaimer/` — safety guidance and service disclaimer
- `/dashboard/` — private reports and potential matches for the signed-in user
- `/messages/` and `/notifications/` — private match conversations and updates
- `/reports/new/` — create Lost or Found report, with optional multiple photos and structured India location fields
- `/reports/<id>/` — owner-only report details and close action
- `/admin-dashboard/` — staff-only overview
- `/admin/` — Django administration

There is no public report directory or public search. Report photos are served through an owner-checked view. The original Member 1 JavaScript is retained for reference only; its localStorage demo accounts, seeded reports and browser-only matching are not used in the production Django pages.

## Windows setup

**First follow `SETUP_POSTGRESQL.md`; it replaces the steps below for this PostgreSQL version.**
From the folder containing `manage.py`:

```powershell
py -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` and set your Gemini API key:

```env
GEMINI_API_KEY=YOUR_REAL_GEMINI_API_KEY
```

Then:

```powershell
python manage.py migrate
python manage.py createsuperuser
python manage.py check
python manage.py runserver
```

If you already have a working `venv`, database and superuser in your existing project folder, do not recreate them. Back up your current folder first, then replace the project source files with this package. Keep your existing `.env` and `db.sqlite3` files; do not overwrite them with archive copies.

Open `http://127.0.0.1:8000/`.

## AI matching
A submitted report is saved first. The matching pipeline first compares normalized item names (including a small synonym list) and only then generates/reuses embeddings for compatible Lost↔Found reports belonging to different users. Scores combine available text (40%), image (40%) and structured location (20%) signals, with missing signals skipped and weights renormalised. Date is contextual only, not a score factor. Matches show only the other item's name, district and score; report details and photos remain owner-only. A similarity score is a ranking signal, not a probability or proof of ownership.

Existing match rows whose report names identify different item types are marked `rejected` and retained. Reprocessing does not reactivate rejected pairs, and users cannot see or open them.

If Gemini is unavailable or the key is missing, the report remains saved and the matching error is logged. After fixing the key, retry with:

```powershell
python manage.py reprocess_matching
```

## Private chat and safe returns
Each potential match has a private chat for its two report owners. Users acknowledge a safety note before their first visit. The person who lost the item can provide verification answers, the finder records a verification decision, and both users must confirm a verified return before either report is closed. Messages, verification answers, acknowledgements and completion confirmations are retained with the match.

The original standalone prototype's fake localStorage functionality is not used by the live site. PostgreSQL configuration is retained, while local development defaults to SQLite.
