import os
import sqlite3
import psycopg

SQLITE_PATH = os.environ.get("SQLITE_PATH", os.path.join("instance", "handduel.sqlite3"))
DATABASE_URL = os.environ.get("DATABASE_URL")
if not DATABASE_URL:
    raise SystemExit("Set DATABASE_URL to your Neon PostgreSQL connection string first.")

tables = {
    "users": ["id", "username", "email", "password_hash", "created_at", "balance"],
    "sessions": ["token_hash", "user_id", "expires_at"],
    "challenges": ["id", "creator_id", "opponent_id", "stake", "hidden_hand", "salt",
                   "commitment", "invite_code", "visibility", "opponent_guess", "status",
                   "winner_id", "created_at", "expires_at", "settled_at"],
    "daily_claims": ["user_id", "claim_date", "amount"],
}

source = sqlite3.connect(SQLITE_PATH)
source.row_factory = sqlite3.Row
target = psycopg.connect(DATABASE_URL.replace("postgres://", "postgresql://", 1))
try:
    with target.transaction():
        target.execute("TRUNCATE daily_claims, challenges, sessions, users RESTART IDENTITY CASCADE")
        for table, columns in tables.items():
            rows = source.execute(f"SELECT {', '.join(columns)} FROM {table}").fetchall()
            if not rows:
                continue
            col_sql = ", ".join(columns)
            placeholders = ", ".join(["%s"] * len(columns))
            for row in rows:
                target.execute(
                    f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders})",
                    tuple(row[column] for column in columns),
                )
        target.execute("""
            SELECT setval(pg_get_serial_sequence('users', 'id'),
                          COALESCE((SELECT MAX(id) FROM users), 1),
                          EXISTS(SELECT 1 FROM users))
        """)
    print("Migration complete. Existing users, balances, sessions and match history were copied.")
finally:
    target.close()
    source.close()
