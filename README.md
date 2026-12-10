# HandDuel — account-based multiplayer build

This build replaces the old browser-only demo economy and simulated bot lobby with a server-backed player challenge flow.

## What changed

- Account registration and sign-in with PBKDF2 password hashing and expiring server sessions.
- The signed-in account username appears in the home screen and can be changed in Settings.
- Server-owned virtual coin balances, daily reward claims, win/loss statistics and match history.
- Create a live challenge by choosing a stake and hiding the paper in the left or right hand.
- A challenge is stored on the server with a SHA-256 commitment. The hidden hand and salt are not sent to the opponent before settlement.
- Each challenge has a six-character invite code. Share it with a friend; they sign in with their own account, enter the code, and solve the challenge.
- Choose **Open lobby** to let any eligible player solve it, or **Invite only** to hide it from the public lobby and require the invite code.
- Both stakes are held server-side. The server settles the result once, pays the winner, and updates both account balances.
- A creator can cancel an unaccepted challenge and receive the held stake back. Challenges expire after one hour and are refunded.
- The old local demo coins, history and simulated bot opponents are no longer used. The browser's old demo state is removed automatically; the “Remove old demo data” action only clears leftover demo data and does not reset an account.
- Home-screen Friends and Account controls are aligned in the top navigation. Sign out is available from the Friends & Challenges panel.

All coins are virtual and have no cash value. This build does not process real-money wagers or payments.

## Run locally on Windows / XAMPP

XAMPP is not required for the Flask application itself; use its `htdocs` folder only as a convenient project location.

```powershell
cd D:\xampp\htdocs\handduel_deploy
python -m venv venv
.\venv\Scripts\activate
python -m pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:5000`.

For local testing, the `app.py` runner enables Werkzeug explicitly. Do not expose that development server to the public internet.

## Two-account test

1. Open HandDuel in a normal browser window and register Account A with a unique email and username.
2. Open a private/incognito window (or another browser) and register Account B with a different email and username.
3. On Account A, choose **Create Duel**, select a stake, tap the left or right hand, and post the challenge.
4. Copy the six-character invite code shown in the Friends panel / active challenge card.
5. On Account B, open **Friends**, enter the code, and find the challenge. Account B can also choose a live challenge from the lobby.
6. Account B selects a hand and confirms. The server settles the result and updates both balances.
7. Account A receives the result on the next dashboard refresh (normally within three seconds). Both accounts can inspect their match history.
8. Sign out from the Friends & Challenges panel or the Account icon.

Use two different browser profiles or devices. Two tabs in the same browser share local storage and may reuse the same signed-in session.

## Data storage

By default, SQLite is stored at `instance/handduel.sqlite3`. Existing user records from the previous starter database are retained; the `balance` column and challenge invite-code column are migrated automatically when needed. Old room-based prototype tables are left untouched but are no longer used by this interface.

Set `DATABASE_PATH` to a persistent database path if needed. Back up the SQLite file regularly. SQLite is suitable for a single-instance pilot, not horizontal scaling.

## Environment variables

Copy `.env.example` and set a strong `SECRET_KEY`. Also configure `DATABASE_PATH` if your host requires a persistent disk. For production, configure HTTPS and exact trusted origins.

## Production deployment cautions

- Use PostgreSQL for a multi-instance deployment and a shared transaction-safe database.
- Add rate limiting, email verification, password reset, account deletion/export, abuse reporting, privacy policy and terms before a public launch.
- Use a persistent database and backups. Do not rely on ephemeral hosting storage.
- This interface refreshes lobby and challenge status by polling the dashboard every three seconds. It does not yet use a fully managed WebSocket reconnection flow.
- Have the challenge settlement and authentication logic security-reviewed before public scale.
- No Pesapal integration or real-money payment handling is included. Do not accept deposits or promise cash payouts in this build.
