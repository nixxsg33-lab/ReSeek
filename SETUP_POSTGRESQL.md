# ReSeek: PostgreSQL setup (Windows)

1. Install PostgreSQL from postgresql.org. Remember the password you give the `postgres` user.
2. Open **pgAdmin**, right-click Databases > Create > Database, and name it `reseek`.
3. Put your own `.env` file next to `manage.py` and add these lines (keep your GEMINI_API_KEY line):

```
DB_ENGINE=postgresql
DB_NAME=reseek
DB_USER=postgres
DB_PASSWORD=your_postgres_password
DB_HOST=localhost
DB_PORT=5432
```

4. In the VS Code terminal, inside the folder with `manage.py`, run one line at a time:

```powershell
py -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
python manage.py migrate
python manage.py loaddata data_from_sqlite.json
python manage.py runserver
```

Run `loaddata` only once, on the new empty database. Do not run `createsuperuser`; your old accounts are loaded.

`db.sqlite3` is kept as a backup. To go back to it, set `DB_ENGINE=sqlite`.
`data_from_sqlite.json` contains your users' data, so don't share it. Delete it after loading.
