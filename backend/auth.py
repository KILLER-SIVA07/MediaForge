import hashlib
import hmac
import logging
import os
import secrets
import threading
import time
import uuid

from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .mail import MailUnavailable, send_verification, smtp_enabled


SESSION_COOKIE = 'mf_session'
VERIFY_COOKIE = 'mf_verify'
SESSION_SECONDS = 7 * 86400
CODE_SECONDS = 600
RESEND_SECONDS = 60
CODE_ATTEMPTS = 5
EMAIL_UNAVAILABLE = 'We could not send a verification code right now. Please try again later.'
LOCAL_MAIL_SETUP = (
    'Gmail setup is required before you can create an account. '
    r'In PowerShell from the MediaForge folder, run .venv\Scripts\python.exe -m backend.mail.'
)
PASSWORD_WORKERS = threading.BoundedSemaphore(2)
LOOPBACK = {'127.0.0.1', '::1', 'localhost'}
LOGGER = logging.getLogger(__name__)


class LoginInput(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


class RegisterInput(LoginInput):
    name: str = Field(max_length=80)


class VerifyInput(BaseModel):
    code: str = Field(pattern=r'^[0-9]{6}$')


def initialize_auth(connection):
    connection.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY, email TEXT UNIQUE, name TEXT, password TEXT,
            role TEXT DEFAULT 'user', email_verified_at REAL
        );
        CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, uid TEXT, expires REAL);
        CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires);
        CREATE TABLE IF NOT EXISTS email_verifications (
            token TEXT PRIMARY KEY, email TEXT NOT NULL, name TEXT, password TEXT, uid TEXT,
            code_hash TEXT NOT NULL, sent_at REAL NOT NULL, expires REAL NOT NULL, attempts INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS verifications_expiry ON email_verifications(expires);
        CREATE TABLE IF NOT EXISTS auth_limits (
            bucket TEXT PRIMARY KEY, hits INTEGER NOT NULL, reset_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS auth_limits_expiry ON auth_limits(reset_at);
    """)
    if not any(column[1] == 'email_verified_at' for column in connection.execute('PRAGMA table_info(users)')):
        connection.execute('ALTER TABLE users ADD COLUMN email_verified_at REAL')
    connection.commit()


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def code_hash(token, code):
    # The browser holds the random key. SQLite stores only its digest.
    return hmac.new(token.encode(), code.encode(), 'sha256').hexdigest()


def password_digest(password, salt, legacy=False):
    with PASSWORD_WORKERS:
        return hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt), n=16384 if legacy else 32768,
            r=8, p=1 if legacy else 3, maxmem=64 * 1024 * 1024,
        ).hex()


def hash_password(password):
    salt = secrets.token_hex(16)
    return 'scrypt$' + salt + '$' + password_digest(password, salt)


def valid_password(password, stored):
    legacy = not stored.startswith('scrypt$')
    try:
        salt, expected = stored.split(':') if legacy else stored.split('$')[1:]
        return hmac.compare_digest(expected, password_digest(password, salt, legacy))
    except ValueError:
        return False


DUMMY_PASSWORD = hash_password(secrets.token_urlsafe(32))


def email_address(value):
    return validate_email(value.strip(), check_deliverability=False, allow_smtputf8=False).ascii_email.lower()


def secure_cookie(request):
    return os.getenv('SECURE_COOKIE') == '1' or request.url.scheme in {'https', 'wss'}


def allow_unverified_local(request):
    return (
        not smtp_enabled() and not secure_cookie(request) and request.client is not None
        and request.client.host in LOOPBACK and request.url.hostname in LOOPBACK
    )


def set_cookie(response, request, key, value, seconds, path='/'):
    response.set_cookie(key, value, max_age=seconds, path=path, httponly=True,
                        secure=secure_cookie(request), samesite='strict')


def clear_cookie(response, request, key, path='/'):
    response.delete_cookie(key, path=path, secure=secure_cookie(request), httponly=True, samesite='strict')


def limit(connection, bucket, value, max_hits, seconds, now):
    key = token_hash(f'{bucket}:{value}')
    row = connection.execute('SELECT hits, reset_at FROM auth_limits WHERE bucket=?', (key,)).fetchone()
    if row and row['reset_at'] > now:
        if row['hits'] >= max_hits:
            retry = max(1, int(row['reset_at'] - now + 1))
            raise HTTPException(429, 'Too many attempts. Wait before trying again.', headers={'Retry-After': str(retry)})
        connection.execute('UPDATE auth_limits SET hits=hits+1 WHERE bucket=?', (key,))
    else:
        connection.execute('INSERT OR REPLACE INTO auth_limits VALUES(?,1,?)', (key, now + seconds))


def client_ip(request):
    return request.client.host if request.client else 'unknown'


def public_account(row):
    return {key: row[key] for key in ('id', 'email', 'name', 'role')}


class Auth:
    def __init__(self, db):
        self.db = db
        self.router = APIRouter(prefix='/api/auth')
        self.router.add_api_route('/register', self.register, methods=['POST'])
        self.router.add_api_route('/login', self.login, methods=['POST'])
        self.router.add_api_route('/verify-email', self.verify, methods=['POST'])
        self.router.add_api_route('/resend-code', self.resend, methods=['POST'])
        self.router.add_api_route('/verification', self.verification, methods=['GET'])
        self.router.add_api_route('/cancel-verification', self.cancel_verification, methods=['POST'])
        self.router.add_api_route('/logout', self.logout, methods=['POST'])
        self.router.add_api_route('/profile', self.profile, methods=['GET'])

    def user(self, request):
        token = request.cookies.get(SESSION_COOKIE, '')
        with self.db() as connection:
            row = connection.execute("""
                SELECT users.id, users.email, users.name, users.role, users.email_verified_at
                FROM sessions JOIN users ON sessions.uid=users.id
                WHERE sessions.token=? AND sessions.expires>?
            """, (token_hash(token), time.time())).fetchone()
        if row is None or (row['email_verified_at'] is None and not allow_unverified_local(request)):
            raise HTTPException(401, 'Sign in first.')
        return public_account(row)

    def profile(self, request: Request):
        return self.user(request)

    def new_session(self, connection, request, account, now):
        connection.execute('DELETE FROM sessions WHERE expires<=? OR token=?',
                           (now, token_hash(request.cookies.get(SESSION_COOKIE, ''))))
        token = secrets.token_urlsafe(32)
        connection.execute('INSERT INTO sessions(token, uid, expires) VALUES(?,?,?)',
                           (token_hash(token), account['id'], now + SESSION_SECONDS))
        response = JSONResponse(account)
        set_cookie(response, request, SESSION_COOKIE, token, SESSION_SECONDS)
        clear_cookie(response, request, VERIFY_COOKIE, '/api/auth')
        return response

    def register(self, data: RegisterInput, request: Request):
        name = data.name.strip()
        if not name or len(data.password) < 8:
            raise HTTPException(400, 'Enter a name and a password of at least 8 characters.')
        try:
            email = email_address(data.email)
        except EmailNotValidError as exc:
            raise HTTPException(400, 'Enter a valid email address.') from exc
        return self.start_verification(request, email, name=name, password=data.password)

    def login(self, data: LoginInput, request: Request):
        email = data.email.strip().lower()
        try:
            email = email_address(email)
        except EmailNotValidError:
            pass  # Local accounts may predate address validation.
        now = time.time()
        with self.db() as connection:
            connection.execute('BEGIN IMMEDIATE')
            connection.execute('DELETE FROM auth_limits WHERE reset_at<=?', (now,))
            limit(connection, 'login-ip', client_ip(request), 30, 300, now)
            limit(connection, 'login-email', email, 10, 300, now)
            row = connection.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone()
        if not valid_password(data.password, row['password'] if row else DUMMY_PASSWORD) or row is None:
            raise HTTPException(401, 'Invalid email or password.')
        upgrade = hash_password(data.password) if not row['password'].startswith('scrypt$') else None
        if row['email_verified_at'] is None and not allow_unverified_local(request):
            return self.start_verification(request, row['email'], uid=row['id'], password_hash=upgrade)
        with self.db() as connection:
            if upgrade:
                connection.execute('UPDATE users SET password=? WHERE id=? AND password=?',
                                   (upgrade, row['id'], row['password']))
            return self.new_session(connection, request, public_account(row), now)

    def verification_response(self, request, token, email):
        response = JSONResponse({
            'verification_required': True, 'email': email, 'resend_after': RESEND_SECONDS,
        }, status_code=202)
        set_cookie(response, request, VERIFY_COOKIE, token, CODE_SECONDS, '/api/auth')
        return response

    def deliver_code(self, email, code):
        try:
            send_verification(email, code, CODE_SECONDS // 60)
        except MailUnavailable as exc:
            LOGGER.warning('%s', exc)
            raise HTTPException(503, EMAIL_UNAVAILABLE) from exc

    def send_limits(self, connection, request, email, now):
        connection.execute('DELETE FROM auth_limits WHERE reset_at<=?', (now,))
        limit(connection, 'otp-send-ip', client_ip(request), 20, 3600, now)
        limit(connection, 'otp-send-email', email, 5, 3600, now)

    def start_verification(self, request, email, *, name=None, password=None, uid=None, password_hash=None):
        if not smtp_enabled():
            help_text = LOCAL_MAIL_SETUP if allow_unverified_local(request) else EMAIL_UNAVAILABLE
            raise HTTPException(503, help_text)
        now = time.time()
        token = secrets.token_urlsafe(32)
        key = token_hash(token)
        code = f'{secrets.randbelow(1_000_000):06d}'
        digest = code_hash(token, code)
        with self.db() as connection:
            connection.execute('BEGIN IMMEDIATE')
            self.send_limits(connection, request, email, now)
            connection.execute('DELETE FROM email_verifications WHERE expires<=? OR token=?',
                               (now, token_hash(request.cookies.get(VERIFY_COOKIE, ''))))
            existing = connection.execute('SELECT id FROM users WHERE email=?', (email,)).fetchone()

        stored = hash_password(password) if password is not None else password_hash
        duplicate = uid is None and existing is not None
        with self.db() as connection:
            connection.execute("""
                INSERT INTO email_verifications(token,email,name,password,uid,code_hash,sent_at,expires,attempts)
                VALUES(?,?,?,?,?,?,?,?,0)
            """, (key, email, None if duplicate else name, None if duplicate else stored,
                  uid, digest, now, now + CODE_SECONDS))
        if duplicate:
            return self.verification_response(request, token, email)
        try:
            self.deliver_code(email, code)
        except HTTPException:
            with self.db() as connection:
                connection.execute('DELETE FROM email_verifications WHERE token=? AND code_hash=?', (key, digest))
            raise
        return self.verification_response(request, token, email)

    def pending(self, connection, token, now):
        row = connection.execute('SELECT * FROM email_verifications WHERE token=?', (token_hash(token),)).fetchone()
        if row is None or row['expires'] <= now:
            raise HTTPException(400, 'This verification has expired or is unavailable. Start again.')
        return row

    def verification(self, request: Request):
        now = time.time()
        with self.db() as connection:
            row = self.pending(connection, request.cookies.get(VERIFY_COOKIE, ''), now)
        return {
            'verification_required': True, 'email': row['email'],
            'resend_after': max(0, int(row['sent_at'] + RESEND_SECONDS - now + 1)),
        }

    def verify(self, data: VerifyInput, request: Request):
        token = request.cookies.get(VERIFY_COOKIE, '')
        now = time.time()
        with self.db() as connection:
            connection.execute('BEGIN IMMEDIATE')
            row = self.pending(connection, token, now)
            if row['attempts'] >= CODE_ATTEMPTS:
                raise HTTPException(429, 'Too many incorrect codes. Request a new code.')
            if not hmac.compare_digest(row['code_hash'], code_hash(token, data.code)):
                connection.execute('UPDATE email_verifications SET attempts=attempts+1 WHERE token=?', (row['token'],))
                connection.commit()
                raise HTTPException(400, 'That verification code is incorrect.')

            if row['uid'] is None:
                if row['password'] is None or connection.execute('SELECT 1 FROM users WHERE email=?', (row['email'],)).fetchone():
                    raise HTTPException(409, 'Sign in to continue with this address.')
                role = 'user' if connection.execute('SELECT 1 FROM users LIMIT 1').fetchone() else 'admin'
                account = {'id': uuid.uuid4().hex, 'email': row['email'], 'name': row['name'], 'role': role}
                connection.execute("""
                    INSERT INTO users(id,email,name,password,role,email_verified_at) VALUES(?,?,?,?,?,?)
                """, (account['id'], account['email'], account['name'], row['password'], role, now))
            else:
                current = connection.execute('SELECT * FROM users WHERE id=? AND email=?', (row['uid'], row['email'])).fetchone()
                if current is None or current['email_verified_at'] is not None:
                    raise HTTPException(400, 'This verification is unavailable. Sign in again.')
                account = public_account(current)
                connection.execute('UPDATE users SET email_verified_at=?, password=COALESCE(?,password) WHERE id=?',
                                   (now, row['password'], row['uid']))
                connection.execute('DELETE FROM sessions WHERE uid=?', (row['uid'],))
            connection.execute('DELETE FROM email_verifications WHERE email=?', (row['email'],))
            return self.new_session(connection, request, account, now)

    def resend(self, request: Request):
        token = request.cookies.get(VERIFY_COOKIE, '')
        now = time.time()
        code = f'{secrets.randbelow(1_000_000):06d}'
        digest = code_hash(token, code)
        with self.db() as connection:
            connection.execute('BEGIN IMMEDIATE')
            row = self.pending(connection, token, now)
            cooldown = row['sent_at'] + RESEND_SECONDS - now
            if cooldown > 0:
                raise HTTPException(429, 'Wait before requesting another code.', headers={'Retry-After': str(int(cooldown + 1))})
            self.send_limits(connection, request, row['email'], now)
            connection.execute("""
                UPDATE email_verifications SET code_hash=?, sent_at=?, expires=?, attempts=0 WHERE token=?
            """, (digest, now, now + CODE_SECONDS, row['token']))
        if row['uid'] is not None or row['password'] is not None:
            try:
                self.deliver_code(row['email'], code)
            except HTTPException:
                with self.db() as connection:
                    connection.execute("""
                        UPDATE email_verifications SET code_hash=?, sent_at=?, expires=?, attempts=?
                        WHERE token=? AND code_hash=?
                    """, (row['code_hash'], row['sent_at'], row['expires'], row['attempts'], row['token'], digest))
                raise
        return self.verification_response(request, token, row['email'])

    def cancel_verification(self, request: Request):
        token = request.cookies.get(VERIFY_COOKIE, '')
        with self.db() as connection:
            connection.execute('DELETE FROM email_verifications WHERE token=?', (token_hash(token),))
        response = JSONResponse({'ok': True})
        clear_cookie(response, request, VERIFY_COOKIE, '/api/auth')
        return response

    def logout(self, request: Request):
        token = request.cookies.get(SESSION_COOKIE, '')
        with self.db() as connection:
            connection.execute('DELETE FROM sessions WHERE token=?', (token_hash(token),))
        response = self.cancel_verification(request)
        clear_cookie(response, request, SESSION_COOKIE)
        return response
