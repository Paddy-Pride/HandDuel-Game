import os, re, secrets, sqlite3, hashlib, hmac, time, json, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv
from functools import wraps
from flask import Flask, render_template, request, jsonify, g
from flask_socketio import SocketIO

load_dotenv()
DATABASE_URL = os.environ.get('DATABASE_URL')
if DATABASE_URL:
    import psycopg
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
    from psycopg import IntegrityError as PostgresIntegrityError
    _dsn = DATABASE_URL.replace('postgres://', 'postgresql://', 1)
    DB_POOL = ConnectionPool(conninfo=_dsn, min_size=1, max_size=8, timeout=10, open=False)
    DB_POOL.open(wait=False)
    DB_INTEGRITY_ERROR = (sqlite3.IntegrityError, PostgresIntegrityError)
else:
    DB_INTEGRITY_ERROR = sqlite3.IntegrityError

ROOT = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.environ.get('DATABASE_PATH', os.path.join(ROOT, 'instance', 'handduel.sqlite3'))
os.makedirs(os.path.dirname(os.path.abspath(DATABASE)), exist_ok=True)
app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY') or secrets.token_hex(32)
socketio = SocketIO(app, cors_allowed_origins=os.environ.get('CORS_ORIGINS', '').split(',') if os.environ.get('CORS_ORIGINS') else [], async_mode='threading')


class PostgresConnection:
    def __init__(self, connection, pool=None):
        self.connection = connection
        self.pool = pool
    def execute(self, sql, params=None):
        sql = sql.replace('BEGIN IMMEDIATE', 'BEGIN').replace('?', '%s')
        return self.connection.execute(sql, params or ())
    def commit(self): return self.connection.commit()
    def rollback(self): return self.connection.rollback()
    def close(self):
        if self.pool:
            self.pool.putconn(self.connection)
        else:
            self.connection.close()


def db():
    if 'db' not in g:
        if DATABASE_URL:
            g.db = PostgresConnection(DB_POOL.getconn(), DB_POOL)
            g.db.connection.row_factory = dict_row
        else:
            g.db = sqlite3.connect(DATABASE, timeout=15)
            g.db.row_factory = sqlite3.Row
            g.db.execute('PRAGMA foreign_keys=ON')
            g.db.execute('PRAGMA busy_timeout=15000')
    return g.db


def lock_user_row(connection, user_id):
    """Serialize balance/challenge actions for one account on PostgreSQL."""
    suffix = ' FOR UPDATE' if DATABASE_URL else ''
    return connection.execute('SELECT id FROM users WHERE id=?' + suffix, (user_id,)).fetchone()


def select_challenge_for_update(connection, challenge_id):
    """Lock a challenge while another player is accepting or cancelling it."""
    suffix = ' FOR UPDATE' if DATABASE_URL else ''
    return connection.execute('SELECT * FROM challenges WHERE id=?' + suffix, (challenge_id,)).fetchone()


@app.teardown_appcontext
def close_db(_):
    conn = g.pop('db', None)
    if conn:
        conn.close()


def init_db():
    if DATABASE_URL:
        dsn = DATABASE_URL.replace('postgres://', 'postgresql://', 1)
        with psycopg.connect(dsn) as c:
            c.execute('''CREATE TABLE IF NOT EXISTS users(
              id BIGSERIAL PRIMARY KEY, username TEXT NOT NULL, email TEXT NOT NULL,
              password_hash TEXT NOT NULL, balance INTEGER NOT NULL DEFAULT 10000,
              email_verified BOOLEAN NOT NULL DEFAULT FALSE, created_at BIGINT NOT NULL)''')
            c.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified BOOLEAN NOT NULL DEFAULT FALSE')
            c.execute('''CREATE TABLE IF NOT EXISTS email_tokens(
              id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              token_hash TEXT NOT NULL UNIQUE, purpose TEXT NOT NULL CHECK(purpose IN ('verify','reset')),
              expires_at BIGINT NOT NULL, used_at BIGINT, created_at BIGINT NOT NULL)''')
            c.execute('CREATE INDEX IF NOT EXISTS idx_email_tokens_user ON email_tokens(user_id,purpose,expires_at)')
            c.execute('CREATE UNIQUE INDEX IF NOT EXISTS users_username_lower_uq ON users (LOWER(username))')
            c.execute('CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_uq ON users (LOWER(email))')
            c.execute('''CREATE TABLE IF NOT EXISTS sessions(
              token_hash TEXT PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              expires_at BIGINT NOT NULL)''')
            c.execute('''CREATE TABLE IF NOT EXISTS challenges(
              id TEXT PRIMARY KEY, creator_id BIGINT NOT NULL REFERENCES users(id),
              opponent_id BIGINT REFERENCES users(id), stake INTEGER NOT NULL CHECK(stake > 0),
              hidden_hand TEXT NOT NULL CHECK(hidden_hand IN ('left','right')), salt TEXT NOT NULL,
              commitment TEXT NOT NULL, invite_code TEXT UNIQUE,
              visibility TEXT NOT NULL DEFAULT 'public' CHECK(visibility IN ('public','private')),
              opponent_guess TEXT CHECK(opponent_guess IN ('left','right')),
              status TEXT NOT NULL CHECK(status IN ('open','settled','cancelled','expired')),
              winner_id BIGINT REFERENCES users(id), created_at BIGINT NOT NULL,
              expires_at BIGINT NOT NULL, settled_at BIGINT)''')
            c.execute('''CREATE TABLE IF NOT EXISTS daily_claims(
              user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              claim_date TEXT NOT NULL, amount INTEGER NOT NULL,
              PRIMARY KEY(user_id, claim_date))''')
            c.execute('CREATE INDEX IF NOT EXISTS idx_sessions_expiry ON sessions(expires_at)')
            c.execute('CREATE INDEX IF NOT EXISTS idx_challenges_open ON challenges(status, expires_at, created_at)')
            c.execute('CREATE INDEX IF NOT EXISTS idx_challenges_creator ON challenges(creator_id, created_at)')
            c.execute('CREATE INDEX IF NOT EXISTS idx_challenges_opponent ON challenges(opponent_id, created_at)')
        return

    with sqlite3.connect(DATABASE) as c:
        c.execute('PRAGMA foreign_keys=ON')
        c.executescript('''
        CREATE TABLE IF NOT EXISTS users(
          id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
          email TEXT NOT NULL UNIQUE COLLATE NOCASE, password_hash TEXT NOT NULL,
          balance INTEGER NOT NULL DEFAULT 10000, email_verified INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS email_tokens(
          id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          token_hash TEXT NOT NULL UNIQUE, purpose TEXT NOT NULL CHECK(purpose IN ('verify','reset')),
          expires_at INTEGER NOT NULL, used_at INTEGER, created_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_email_tokens_user ON email_tokens(user_id,purpose,expires_at);
        CREATE TABLE IF NOT EXISTS sessions(
          token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          expires_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS challenges(
          id TEXT PRIMARY KEY, creator_id INTEGER NOT NULL REFERENCES users(id),
          opponent_id INTEGER REFERENCES users(id), stake INTEGER NOT NULL CHECK(stake > 0),
          hidden_hand TEXT NOT NULL CHECK(hidden_hand IN ('left','right')), salt TEXT NOT NULL,
          commitment TEXT NOT NULL, invite_code TEXT UNIQUE, visibility TEXT NOT NULL DEFAULT 'public' CHECK(visibility IN ('public','private')), opponent_guess TEXT CHECK(opponent_guess IN ('left','right')),
          status TEXT NOT NULL CHECK(status IN ('open','settled','cancelled','expired')),
          winner_id INTEGER REFERENCES users(id), created_at INTEGER NOT NULL,
          expires_at INTEGER NOT NULL, settled_at INTEGER
        );
        CREATE TABLE IF NOT EXISTS daily_claims(
          user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          claim_date TEXT NOT NULL, amount INTEGER NOT NULL,
          PRIMARY KEY(user_id, claim_date)
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_expiry ON sessions(expires_at);
        CREATE INDEX IF NOT EXISTS idx_challenges_open ON challenges(status, expires_at, created_at);
        CREATE INDEX IF NOT EXISTS idx_challenges_creator ON challenges(creator_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_challenges_opponent ON challenges(opponent_id, created_at);
        ''')
        cols = {r[1] for r in c.execute('PRAGMA table_info(users)').fetchall()}
        if 'balance' not in cols:
            c.execute('ALTER TABLE users ADD COLUMN balance INTEGER NOT NULL DEFAULT 10000')
        if 'email_verified' not in cols:
            c.execute('ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0')
        challenge_cols = {r[1] for r in c.execute('PRAGMA table_info(challenges)').fetchall()}
        if 'invite_code' not in challenge_cols:
            c.execute('ALTER TABLE challenges ADD COLUMN invite_code TEXT')
        if 'visibility' not in challenge_cols:
            c.execute("ALTER TABLE challenges ADD COLUMN visibility TEXT NOT NULL DEFAULT 'public'")


init_db()


def pw_hash(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 310000)
    return salt.hex() + ':' + digest.hex()


def send_account_email(recipient, subject, body):
    # Prefer SendGrid for production delivery to any recipient. Resend remains
    # as a fallback until the SendGrid key is configured on the hosting service.
    sendgrid_key = os.environ.get('SENDGRID_API_KEY', '').strip()
    if sendgrid_key:
        sender_email = os.environ.get('SENDGRID_FROM_EMAIL', 'techlyf.inc@gmail.com').strip()
        sender_name = os.environ.get('SENDGRID_FROM_NAME', 'HandDuel').strip()
        payload = json.dumps({
            'personalizations': [{'to': [{'email': recipient}]}],
            'from': {'email': sender_email, 'name': sender_name},
            'subject': subject,
            'content': [{'type': 'text/plain', 'value': body}]
        }).encode('utf-8')
        req = urllib.request.Request(
            'https://api.sendgrid.com/v3/mail/send',
            data=payload,
            headers={
                'Authorization': f'Bearer {sendgrid_key}',
                'Content-Type': 'application/json',
                'User-Agent': 'HandDuel/1.0'
            },
            method='POST'
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                app.logger.info('Account email accepted by SendGrid (HTTP %s).', response.status)
                return response.status in (200, 202)
        except urllib.error.HTTPError as error:
            detail = error.read().decode('utf-8', errors='replace')[:500]
            app.logger.error('SendGrid rejected account email (HTTP %s): %s', error.code, detail)
            return False
        except Exception as error:
            app.logger.error('SendGrid account email request failed: %s', str(error)[:300])
            return False

    # Temporary fallback for the existing Resend setup.
    resend_key = os.environ.get('RESEND_API_KEY', '').strip()
    if not resend_key:
        app.logger.warning('Account email not sent: configure SENDGRID_API_KEY.')
        return False
    sender = os.environ.get('RESEND_FROM', 'HandDuel <onboarding@resend.dev>').strip()
    payload = json.dumps({
        'from': sender,
        'to': [recipient],
        'subject': subject,
        'text': body
    }).encode('utf-8')
    req = urllib.request.Request(
        'https://api.resend.com/emails',
        data=payload,
        headers={
            'Authorization': f'Bearer {resend_key}',
            'Content-Type': 'application/json',
            'User-Agent': 'HandDuel/1.0'
        },
        method='POST'
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            result = json.loads(response.read().decode('utf-8') or '{}')
            app.logger.info('Account email accepted by Resend (id=%s).', result.get('id', 'unknown'))
            return True
    except urllib.error.HTTPError as error:
        detail = error.read().decode('utf-8', errors='replace')[:500]
        app.logger.error('Resend rejected account email (HTTP %s): %s', error.code, detail)
        return False
    except Exception as error:
        app.logger.error('Resend account email request failed: %s', str(error)[:300])
        return False


def create_email_token(user_id, purpose, lifetime):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    c = db()
    c.execute('DELETE FROM email_tokens WHERE user_id=? AND purpose=? AND used_at IS NULL', (user_id, purpose))
    c.execute('INSERT INTO email_tokens(user_id,token_hash,purpose,expires_at,created_at) VALUES(?,?,?,?,?)',
              (user_id, hashlib.sha256(token.encode()).hexdigest(), purpose, now + lifetime, now))
    c.commit()
    return token


def send_verification_email(user_id, email, username):
    token = create_email_token(user_id, 'verify', 24 * 60 * 60)
    base = os.environ.get('APP_BASE_URL', 'https://handduel-ybu3.onrender.com').rstrip('/')
    link = f'{base}/?verify={token}'
    sent = send_account_email(email, 'Verify your HandDuel email',
        f'Hi {username},\n\nPlease verify your HandDuel email address using this link (valid for 24 hours):\n{link}\n\nIf you did not create this account, you can ignore this email.')
    if not sent:
        db().execute("UPDATE email_tokens SET used_at=? WHERE user_id=? AND purpose='verify' AND used_at IS NULL", (int(time.time()), user_id))
        db().commit()
    return sent


def pw_verify(password, stored):
    try:
        salt_hex, digest = stored.split(':')
        candidate = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt_hex), 310000).hex()
        return hmac.compare_digest(candidate, digest)
    except Exception:
        return False


def issue_token(user_id):
    token = secrets.token_urlsafe(36)
    db().execute('INSERT INTO sessions VALUES(?,?,?)', (hashlib.sha256(token.encode()).hexdigest(), user_id, int(time.time()) + 60*60*24*30))
    db().commit()
    return token


def current_user():
    auth = request.headers.get('Authorization', '')
    if not auth.startswith('Bearer '):
        return None
    token = auth[7:]
    row = db().execute('''SELECT u.id,u.username,u.email,u.balance,u.email_verified FROM sessions s JOIN users u ON u.id=s.user_id
      WHERE s.token_hash=? AND s.expires_at>?''', (hashlib.sha256(token.encode()).hexdigest(), int(time.time()))).fetchone()
    return dict(row) if row else None


def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user:
            return jsonify(error='Your session has expired. Please sign in again.'), 401
        g.user = user
        return fn(*args, **kwargs)
    return wrapped


def fail(message, status=400):
    return jsonify(error=message), status


def user_public(user_id):
    if not user_id:
        return None
    # Cache counterpart names for this request so dashboard/history rendering
    # does not repeat the same user lookup for every challenge card.
    cache = getattr(g, 'public_user_cache', None)
    if cache is None:
        cache = g.public_user_cache = {}
    if user_id not in cache:
        row = db().execute('SELECT id,username FROM users WHERE id=?', (user_id,)).fetchone()
        cache[user_id] = dict(row) if row else None
    return cache[user_id]


def expire_open_challenges():
    now = int(time.time())
    c = db()
    rows = c.execute("SELECT id,creator_id,stake FROM challenges WHERE status='open' AND expires_at<=?", (now,)).fetchall()
    changed = False
    for row in rows:
        # Keep lock ordering consistent with create/accept/cancel operations:
        # account first, challenge second. This avoids expiry/refund deadlocks.
        lock_user_row(c, row['creator_id'])
        updated = c.execute(
            "UPDATE challenges SET status='expired' WHERE id=? AND status='open' AND expires_at<=?",
            (row['id'], now)
        )
        # Refund only when this request actually transitioned the challenge.
        if updated.rowcount == 1:
            c.execute('UPDATE users SET balance=balance+? WHERE id=?', (row['stake'], row['creator_id']))
            changed = True
    if changed:
        c.commit()


def challenge_view(row, viewer_id, include_result=False, reveal_code=False):
    result = {
      'id': row['id'], 'stake': row['stake'], 'status': row['status'],
      'creator': user_public(row['creator_id']), 'opponent': user_public(row['opponent_id']) if row['opponent_id'] else None,
      'created_at': row['created_at'], 'expires_at': row['expires_at'], 'visibility': row['visibility'], 'invite_code': row['invite_code'] if (viewer_id == row['creator_id'] or reveal_code) else None,
      'is_creator': viewer_id == row['creator_id'], 'commitment': row['commitment']
    }
    if include_result and row['status'] == 'settled':
        result['result'] = {
          'hand': row['hidden_hand'], 'guess': row['opponent_guess'],
          'winner_id': row['winner_id'], 'salt': row['salt'],
          'verified': hashlib.sha256((row['hidden_hand'] + ':' + row['salt']).encode()).hexdigest() == row['commitment']
        }
    return result


@app.get('/')
def index():
    return render_template('index.html')


@app.get('/health')
def health():
    return jsonify(status='ok', service='HandDuel')


@app.post('/api/auth/register')
def register():
    data = request.get_json(silent=True) or {}
    username = str(data.get('username', '')).strip()
    email = str(data.get('email', '')).strip().lower()
    password = str(data.get('password', ''))
    if not re.fullmatch(r'[A-Za-z0-9_]{3,18}', username):
        return fail('Username must be 3–18 letters, numbers or underscores.')
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        return fail('Enter a valid email address.')
    if len(password) < 8:
        return fail('Password must contain at least 8 characters.')
    try:
        if DATABASE_URL:
            cur = db().execute('INSERT INTO users(username,email,password_hash,created_at) VALUES(?,?,?,?) RETURNING id', (username, email, pw_hash(password), int(time.time())))
            new_user_id = cur.fetchone()['id']
        else:
            cur = db().execute('INSERT INTO users(username,email,password_hash,created_at) VALUES(?,?,?,?)', (username, email, pw_hash(password), int(time.time())))
            new_user_id = cur.lastrowid
        db().commit()
    except DB_INTEGRITY_ERROR:
        return fail('That username or email is already registered.', 409)
    email_sent = send_verification_email(new_user_id, email, username)
    return jsonify(token=issue_token(new_user_id), user={'id': new_user_id, 'username': username, 'email': email, 'balance': 10000, 'email_verified': False}, email_sent=email_sent), 201


@app.post('/api/auth/login')
def login():
    data = request.get_json(silent=True) or {}
    identity = str(data.get('email', '')).strip().lower()
    password = str(data.get('password', ''))
    row = db().execute('SELECT * FROM users WHERE email=? OR username=?', (identity, identity)).fetchone()
    if not row or not pw_verify(password, row['password_hash']):
        return fail('Invalid username/email or password.', 401)
    return jsonify(token=issue_token(row['id']), user={'id': row['id'], 'username': row['username'], 'email': row['email'], 'balance': row['balance'], 'email_verified': bool(row['email_verified'])})


@app.post('/api/auth/resend-verification')
def resend_verification():
    data = request.get_json(silent=True) or {}
    email = str(data.get('email', '')).strip().lower()
    row = db().execute('SELECT id,username,email,email_verified FROM users WHERE email=?', (email,)).fetchone()
    if row and not row['email_verified']:
        send_verification_email(row['id'], row['email'], row['username'])
    return jsonify(message='If the account exists and still needs verification, a new verification email has been sent.')


@app.post('/api/auth/verify')
def verify_email():
    data = request.get_json(silent=True) or {}
    token_raw = str(data.get('token', '')).strip()
    token_match = re.match(r'^[A-Za-z0-9_-]+', token_raw)
    token = token_match.group(0) if token_match else ''
    if not token:
        return fail('This verification link is invalid or has expired.', 400)
    digest = hashlib.sha256(token.encode()).hexdigest()
    c = db(); now = int(time.time())
    row = c.execute("SELECT id,user_id FROM email_tokens WHERE token_hash=? AND purpose='verify' AND used_at IS NULL AND expires_at>?", (digest, now)).fetchone()
    if not row:
        return fail('This verification link is invalid or has expired.', 400)
    c.execute('UPDATE users SET email_verified=? WHERE id=?', (True, row['user_id']))
    c.execute('UPDATE email_tokens SET used_at=? WHERE id=? AND used_at IS NULL', (now, row['id']))
    c.commit()
    return jsonify(message='Your email address has been verified.')


@app.post('/api/auth/forgot-password')
def forgot_password():
    data = request.get_json(silent=True) or {}
    email = str(data.get('email', '')).strip().lower()
    row = db().execute('SELECT id,username,email FROM users WHERE email=?', (email,)).fetchone()
    if row:
        token = create_email_token(row['id'], 'reset', 60 * 60)
        base = os.environ.get('APP_BASE_URL', 'https://handduel-ybu3.onrender.com').rstrip('/')
        link = f'{base}/?reset={token}'
        username = row['username']
        sent = send_account_email(row['email'], 'Reset your HandDuel password',
            f'Hi {username},\n\nA password reset was requested for your HandDuel account. Use this link within 1 hour:\n{link}\n\nIf you did not request this, ignore this email.')
        if not sent:
            db().execute("UPDATE email_tokens SET used_at=? WHERE user_id=? AND purpose='reset' AND used_at IS NULL", (int(time.time()), row['id']))
            db().commit()
    return jsonify(message='If an account matches that email, password reset instructions have been sent.')


@app.post('/api/auth/reset-password')
def reset_password():
    data = request.get_json(silent=True) or {}
    token = str(data.get('token', '')).strip()
    password = str(data.get('password', ''))
    if len(password) < 8:
        return fail('Your new password must contain at least 8 characters.')
    if not token:
        return fail('This reset link is invalid or has expired.')
    digest = hashlib.sha256(token.encode()).hexdigest()
    c = db(); now = int(time.time())
    row = c.execute("SELECT id,user_id FROM email_tokens WHERE token_hash=? AND purpose='reset' AND used_at IS NULL AND expires_at>?", (digest, now)).fetchone()
    if not row:
        return fail('This reset link is invalid or has expired.')
    c.execute('UPDATE users SET password_hash=? WHERE id=?', (pw_hash(password), row['user_id']))
    c.execute('UPDATE email_tokens SET used_at=? WHERE id=? AND used_at IS NULL', (now, row['id']))
    c.execute('DELETE FROM sessions WHERE user_id=?', (row['user_id'],))
    c.commit()
    return jsonify(message='Your password has been reset. Please sign in with your new password.')


@app.get('/api/me')
@login_required
def me():
    return jsonify(user=g.user)


@app.patch('/api/profile')
@login_required
def update_profile():
    data = request.get_json(silent=True) or {}
    username = str(data.get('username', '')).strip()
    if not re.fullmatch(r'[A-Za-z0-9_]{3,18}', username):
        return fail('Username must be 3–18 letters, numbers or underscores.')
    try:
        db().execute('UPDATE users SET username=? WHERE id=?', (username, g.user['id']))
        db().commit()
    except DB_INTEGRITY_ERROR:
        return fail('That username is already in use.', 409)
    return jsonify(user={'id': g.user['id'], 'username': username, 'email': g.user['email'], 'balance': g.user['balance']})


@app.post('/api/logout')
@login_required
def logout():
    token = request.headers.get('Authorization', '')[7:]
    db().execute('DELETE FROM sessions WHERE token_hash=?', (hashlib.sha256(token.encode()).hexdigest(),))
    db().commit()
    return jsonify(ok=True)


@app.post('/api/daily-claim')
@login_required
def daily_claim():
    day = datetime.now(timezone(timedelta(hours=3))).date().isoformat()
    c = db()
    try:
        c.execute('INSERT INTO daily_claims(user_id,claim_date,amount) VALUES(?,?,250)', (g.user['id'], day))
        c.execute('UPDATE users SET balance=balance+250 WHERE id=?', (g.user['id'],))
        c.commit()
    except DB_INTEGRITY_ERROR:
        return fail('You have already claimed today’s reward.', 409)
    return jsonify(balance=c.execute('SELECT balance FROM users WHERE id=?', (g.user['id'],)).fetchone()['balance'], amount=250)


@app.get('/api/dashboard')
@login_required
def dashboard():
    expire_open_challenges()
    c = db(); uid = g.user['id']
    user = c.execute('SELECT id,username,email,balance,email_verified FROM users WHERE id=?', (uid,)).fetchone()
    open_rows = c.execute("SELECT * FROM challenges WHERE status='open' AND visibility='public' AND creator_id<>? AND expires_at>? ORDER BY created_at DESC LIMIT 30", (uid, int(time.time()))).fetchall()
    own_open = c.execute("SELECT * FROM challenges WHERE creator_id=? AND status='open' ORDER BY created_at DESC LIMIT 5", (uid,)).fetchall()
    active_joined = c.execute("SELECT * FROM challenges WHERE opponent_id=? AND status='open' ORDER BY created_at DESC LIMIT 1", (uid,)).fetchone()
    history_rows = c.execute("SELECT * FROM challenges WHERE (creator_id=? OR opponent_id=?) AND status IN ('settled','cancelled','expired') ORDER BY COALESCE(settled_at,created_at) DESC LIMIT 12", (uid, uid)).fetchall()
    wins = c.execute('SELECT COUNT(*) n FROM challenges WHERE winner_id=? AND status=\'settled\'', (uid,)).fetchone()['n']
    played = c.execute("SELECT COUNT(*) n FROM challenges WHERE (creator_id=? OR opponent_id=?) AND status='settled'", (uid, uid)).fetchone()['n']
    today = datetime.now(timezone(timedelta(hours=3))).date().isoformat()
    claimed = c.execute('SELECT 1 FROM daily_claims WHERE user_id=? AND claim_date=?', (uid, today)).fetchone() is not None
    active = [challenge_view(r, uid) for r in own_open]
    if active_joined:
        active.append(challenge_view(active_joined, uid))
    history = []
    for r in history_rows:
        item = challenge_view(r, uid, include_result=(r['status'] == 'settled'))
        item['won'] = r['winner_id'] == uid if r['status'] == 'settled' else None
        other_id = r['opponent_id'] if r['creator_id'] == uid else r['creator_id']
        other_user = user_public(other_id) if other_id else None
        item['opponent_name'] = other_user['username'] if other_user else 'Opponent'
        history.append(item)
    return jsonify(user=dict(user), open_challenges=[challenge_view(r, uid) for r in open_rows], active_challenges=active,
                   history=history, stats={'wins': wins, 'losses': max(0, played-wins), 'played': played, 'win_rate': round(wins*100/played) if played else None}, daily_claimed=claimed)


@app.get('/api/lobby')
@login_required
def lobby_page():
    expire_open_challenges()
    try:
        offset = max(0, int(request.args.get('offset', 0)))
        limit = min(30, max(1, int(request.args.get('limit', 15))))
    except (TypeError, ValueError):
        return fail('Invalid lobby page.')
    c = db(); uid = g.user['id']; now = int(time.time())
    total = c.execute("SELECT COUNT(*) n FROM challenges WHERE status='open' AND visibility='public' AND creator_id<>? AND expires_at>?", (uid, now)).fetchone()['n']
    rows = c.execute("SELECT * FROM challenges WHERE status='open' AND visibility='public' AND creator_id<>? AND expires_at>? ORDER BY created_at DESC LIMIT ? OFFSET ?", (uid, now, limit, offset)).fetchall()
    return jsonify(items=[challenge_view(r, uid) for r in rows], total=total, offset=offset, limit=limit, has_more=offset+len(rows)<total)


@app.get('/api/history')
@login_required
def history_page():
    try:
        offset = max(0, int(request.args.get('offset', 0)))
        limit = min(30, max(1, int(request.args.get('limit', 15))))
    except (TypeError, ValueError):
        return fail('Invalid history page.')
    c = db(); uid = g.user['id']
    total = c.execute("SELECT COUNT(*) n FROM challenges WHERE (creator_id=? OR opponent_id=?) AND status IN ('settled','cancelled','expired')", (uid, uid)).fetchone()['n']
    rows = c.execute("SELECT * FROM challenges WHERE (creator_id=? OR opponent_id=?) AND status IN ('settled','cancelled','expired') ORDER BY COALESCE(settled_at,created_at) DESC LIMIT ? OFFSET ?", (uid, uid, limit, offset)).fetchall()
    items = []
    for r in rows:
        item = challenge_view(r, uid, include_result=(r['status'] == 'settled'))
        item['won'] = r['winner_id'] == uid if r['status'] == 'settled' else None
        other_id = r['opponent_id'] if r['creator_id'] == uid else r['creator_id']
        other_user = user_public(other_id) if other_id else None
        item['opponent_name'] = other_user['username'] if other_user else 'Opponent'
        items.append(item)
    return jsonify(items=items, total=total, offset=offset, limit=limit, has_more=offset+len(items)<total)


@app.post('/api/challenges')
@login_required
def create_challenge():
    data = request.get_json(silent=True) or {}
    try: stake = int(data.get('stake'))
    except (TypeError, ValueError): return fail('Choose a valid stake.')
    hand = data.get('hand')
    visibility = data.get('visibility', 'public')
    if visibility not in ('public', 'private'): return fail('Choose open lobby or invite-only visibility.')
    if stake not in (500, 1000, 2000, 5000): return fail('Choose one of the available stakes.')
    if hand not in ('left', 'right'): return fail('Choose the hand that hides the paper.')
    c = db(); uid = g.user['id']; now = int(time.time())
    c.execute('BEGIN IMMEDIATE')
    # Lock the account so two simultaneous create requests cannot both pass
    # the one-open-challenge check or spend the same available balance.
    lock_user_row(c, uid)
    existing = c.execute("SELECT id FROM challenges WHERE status='open' AND creator_id=?", (uid,)).fetchone()
    if existing:
        c.rollback(); return fail('You already have a live challenge. Cancel it or wait for someone to accept it.', 409)
    balance = c.execute('SELECT balance FROM users WHERE id=?', (uid,)).fetchone()['balance']
    if balance < stake:
        c.rollback(); return fail('Your balance is too low for that stake.', 409)
    salt = secrets.token_hex(24)
    commitment = hashlib.sha256((hand + ':' + salt).encode()).hexdigest()
    cid = secrets.token_urlsafe(12)
    invite_code = ''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(6))
    while c.execute('SELECT 1 FROM challenges WHERE invite_code=?', (invite_code,)).fetchone():
        invite_code = ''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(6))
    c.execute('UPDATE users SET balance=balance-? WHERE id=?', (stake, uid))
    c.execute('INSERT INTO challenges(id,creator_id,stake,hidden_hand,salt,commitment,invite_code,visibility,status,created_at,expires_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
              (cid, uid, stake, hand, salt, commitment, invite_code, visibility, 'open', now, now+3600))
    c.commit()
    row = c.execute('SELECT * FROM challenges WHERE id=?', (cid,)).fetchone()
    socketio.emit('lobby_update', {'type':'created'})
    return jsonify(challenge=challenge_view(row, uid), balance=balance-stake), 201


@app.post('/api/challenges/<challenge_id>/accept')
@login_required
def accept_challenge(challenge_id):
    data = request.get_json(silent=True) or {}; guess = data.get('guess')
    if guess not in ('left', 'right'): return fail('Choose left or right.')
    c = db(); uid = g.user['id']; now = int(time.time())
    c.execute('BEGIN IMMEDIATE')
    # Serialize actions by this player, then lock the target challenge. This
    # prevents double acceptance and concurrent spending from the same account.
    lock_user_row(c, uid)
    row = select_challenge_for_update(c, challenge_id)
    if not row or row['status'] != 'open' or row['expires_at'] <= now:
        c.rollback(); return fail('This challenge is no longer available.', 404)
    if row['creator_id'] == uid:
        c.rollback(); return fail('You cannot accept your own challenge.')
    if row['visibility'] == 'private' and str(data.get('invite_code', '')).strip().upper() != row['invite_code']:
        c.rollback(); return fail('This is an invite-only challenge. Enter its valid invite code first.', 403)
    if c.execute("SELECT 1 FROM challenges WHERE status='open' AND creator_id=?", (uid,)).fetchone() or c.execute("SELECT 1 FROM challenges WHERE status='open' AND opponent_id=?", (uid,)).fetchone():
        c.rollback(); return fail('Finish or cancel your current challenge before accepting another.', 409)
    balance = c.execute('SELECT balance FROM users WHERE id=?', (uid,)).fetchone()['balance']
    if balance < row['stake']:
        c.rollback(); return fail('Your balance is too low for this stake.', 409)
    c.execute('UPDATE users SET balance=balance-? WHERE id=?', (row['stake'], uid))
    winner = uid if guess == row['hidden_hand'] else row['creator_id']
    now = int(time.time())
    changed = c.execute(
        "UPDATE challenges SET opponent_id=?,opponent_guess=?,winner_id=?,status='settled',settled_at=? WHERE id=? AND status='open' AND expires_at>?",
        (uid, guess, winner, now, challenge_id, now)
    )
    if changed.rowcount != 1:
        c.rollback()
        return fail('This challenge was just taken by another player. Refresh the lobby and choose another.', 409)
    pot = row['stake'] * 2
    c.execute('UPDATE users SET balance=balance+? WHERE id=?', (pot, winner))
    c.commit()
    settled = c.execute('SELECT * FROM challenges WHERE id=?', (challenge_id,)).fetchone()
    socketio.emit('challenge_settled', {'id': challenge_id}, room='user:'+str(row['creator_id']))
    socketio.emit('challenge_settled', {'id': challenge_id}, room='user:'+str(uid))
    return jsonify(challenge=challenge_view(settled, uid, include_result=True), balance=c.execute('SELECT balance FROM users WHERE id=?', (uid,)).fetchone()['balance'])


@app.get('/api/challenges/code/<code>')
@login_required
def get_challenge_by_code(code):
    expire_open_challenges()
    row = db().execute("SELECT * FROM challenges WHERE invite_code=? AND status='open' AND expires_at>?", (code.upper().strip(), int(time.time()))).fetchone()
    if not row or row['creator_id'] == g.user['id']:
        return fail('Invite code is invalid, expired or belongs to you.', 404)
    return jsonify(challenge=challenge_view(row, g.user['id'], reveal_code=True))


@app.get('/api/challenges/<challenge_id>')
@login_required
def get_challenge(challenge_id):
    row = db().execute('SELECT * FROM challenges WHERE id=?', (challenge_id,)).fetchone()
    if not row or g.user['id'] not in (row['creator_id'], row['opponent_id']): return fail('Challenge not found.', 404)
    return jsonify(challenge=challenge_view(row, g.user['id'], include_result=(row['status'] == 'settled')))


@app.post('/api/challenges/<challenge_id>/cancel')
@login_required
def cancel_challenge(challenge_id):
    c = db(); uid = g.user['id']; c.execute('BEGIN IMMEDIATE')
    lock_user_row(c, uid)
    row = select_challenge_for_update(c, challenge_id)
    if not row or row['creator_id'] != uid or row['status'] != 'open':
        c.rollback(); return fail('Only your own open challenge can be cancelled.', 409)
    changed = c.execute("UPDATE challenges SET status='cancelled' WHERE id=? AND status='open'", (challenge_id,))
    if changed.rowcount != 1:
        c.rollback()
        return fail('This challenge has already been accepted or closed.', 409)
    c.execute('UPDATE users SET balance=balance+? WHERE id=?', (row['stake'], uid)); c.commit()
    return jsonify(ok=True, balance=c.execute('SELECT balance FROM users WHERE id=?', (uid,)).fetchone()['balance'])


@app.errorhandler(500)
def internal_error(_):
    return jsonify(error='Something went wrong on the server. Please try again.'), 500


if __name__ == '__main__':
    # For local Windows/XAMPP testing only. Production uses the Procfile server.
    socketio.run(app, host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=False, allow_unsafe_werkzeug=True)
