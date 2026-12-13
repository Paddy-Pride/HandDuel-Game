# HandDuel — deployment build

## Stack
- Python Flask backend
- Flask-SocketIO package (the current client uses 3-second dashboard polling)
- HTML, CSS and JavaScript frontend
- SQLite for local development
- PostgreSQL for hosted deployment

## Local development
```powershell
python -m venv venv
.\venv\Scripts\activate
python -m pip install -r requirements.txt
python app.py
```
Open http://127.0.0.1:5000.

## Free online deployment (Render + Neon)

This build is configured for a free Render web service and a free Neon PostgreSQL database.
Neon stores accounts, balances and match history persistently. Render's free filesystem is temporary, so do not use SQLite as the hosted database.

1. Keep your original project folder and its `instance/handduel.sqlite3` file safe. It contains the existing local game data. Do not upload that database or your `.env` file to GitHub.
2. Create a **private** GitHub repository and upload the contents of this project folder. Do not upload `venv/`, `.idea/`, `instance/handduel.sqlite3`, or `.env`. The `.gitignore` excludes these local files.
3. Create a free Neon project at https://neon.com/ and copy its PostgreSQL connection string. Keep it private.
4. In Render, choose **New > Blueprint**, connect your GitHub repository, and deploy the `render.yaml` blueprint. If prompted, set `DATABASE_URL` to the Neon connection string. Set `SECRET_KEY` to a long random secret if Render did not generate it automatically.
5. Wait for the Render deploy to finish. Open the service's **Environment** settings and confirm `DATABASE_URL` is set to the Neon connection string. Save changes and redeploy if needed.
6. Before inviting players, migrate the existing SQLite data from your original project folder. Copy `migrate_sqlite_to_postgres.py` into that original folder, activate its virtual environment, then run:
   ```powershell
   python -m pip install "psycopg[binary]>=3.2,<4.0"
   $env:DATABASE_URL="PASTE_YOUR_NEON_CONNECTION_STRING_HERE"
   python migrate_sqlite_to_postgres.py
   ```
   The script copies existing users, account balances, sessions, challenges and daily claims. It does not print passwords or tokens. Run it only once on a new/empty Neon database; it replaces the target HandDuel tables.
7. Open the public `https://YOUR-SERVICE.onrender.com` address and test registration/login and a duel using two separate browser profiles/devices.

## Free-tier notes
- Render free web services sleep after 15 minutes without traffic; the first visit after sleep can take about a minute to wake up.
- Render's free filesystem is temporary, which is why the hosted app uses Neon rather than SQLite.
- Neon Free has monthly compute and network limits; its compute sleeps when idle, while database storage remains.
- Free hosting is suitable for a pilot and may have cold starts or usage limits. It is not a guarantee of uninterrupted production service.

## Important
- All coins are virtual and have no cash value. No deposits, real-money wagers or payouts are implemented.
- Keep `DATABASE_URL` and `SECRET_KEY` private. Never commit them to GitHub.
- Existing account data is not included in this deployment source ZIP. Keep the original local database file until migration is complete.
