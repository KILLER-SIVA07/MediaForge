import getpass
import sqlite3
import sys
import time
from contextlib import closing, contextmanager
from unittest.mock import MagicMock

import pytest
from dotenv import dotenv_values
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import auth, mail


EMAIL = 'creator@example.com'
PASSWORD = 'studio-test-password'
REGISTRATION = {'name': 'Creator', 'email': EMAIL, 'password': PASSWORD}
LOGIN = {'email': EMAIL, 'password': PASSWORD}


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv('MEDIAFORGE_SMTP_HOST', 'smtp.example.com')
    monkeypatch.setenv('MEDIAFORGE_SMTP_USERNAME', 'sender@example.com')
    monkeypatch.setenv('MEDIAFORGE_SMTP_APP_PASSWORD', 'test-only')
    monkeypatch.delenv('SECURE_COOKIE', raising=False)
    sent = []
    monkeypatch.setattr(auth, 'send_verification', lambda email, code, minutes: sent.append((email, code, minutes)))

    @contextmanager
    def db():
        with closing(sqlite3.connect(tmp_path / 'studio.sqlite3')) as connection, connection:
            connection.row_factory = sqlite3.Row
            yield connection

    with db() as connection:
        connection.execute('CREATE TABLE users(id TEXT PRIMARY KEY, email TEXT UNIQUE, name TEXT, password TEXT, role TEXT)')
        auth.initialize_auth(connection)
        auth.initialize_auth(connection)
    app = FastAPI()
    app.include_router(auth.Auth(db).router)
    with TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 1234)) as client:
        yield app, client, db, sent


def test_verification_and_session_lifecycle(studio):
    app, client, db, sent = studio
    response = client.post('/api/auth/register', json=REGISTRATION)
    assert response.json() == {'verification_required': True, 'email': EMAIL, 'resend_after': 60}
    assert response.status_code == 202
    assert 'HttpOnly' in response.headers['set-cookie']
    assert 'SameSite=strict' in response.headers['set-cookie']
    address, code, minutes = sent.pop()
    assert (address, len(code), minutes) == (EMAIL, 6, 10)
    with db() as connection:
        assert connection.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0
        row = connection.execute('SELECT * FROM email_verifications').fetchone()
        assert row['code_hash'] != code and row['password'] != PASSWORD

    assert client.get('/api/auth/verification').json()['email'] == EMAIL
    with TestClient(app) as other:
        assert other.post('/api/auth/verify-email', json={'code': code}).status_code == 400
    challenge = client.cookies.get(auth.VERIFY_COOKIE)
    response = client.post('/api/auth/verify-email', json={'code': code})
    account = response.json()
    assert account['role'] == 'admin'
    assert set(account) == {'id', 'name', 'email', 'role'}
    original = client.cookies.get(auth.SESSION_COOKIE)
    assert client.get('/api/auth/profile').json() == account
    assert client.cookies.get(auth.VERIFY_COOKIE) is None
    with TestClient(app) as other:
        other.cookies.set(auth.VERIFY_COOKIE, challenge)
        assert other.post('/api/auth/verify-email', json={'code': code}).status_code == 400

    assert client.post('/api/auth/login', json=LOGIN).json() == account
    current = client.cookies.get(auth.SESSION_COOKIE)
    assert current != original
    with db() as connection:
        assert [row[0] for row in connection.execute('SELECT token FROM sessions')] == [auth.token_hash(current)]
        connection.execute('UPDATE sessions SET expires=?', (time.time() - 1,))
    assert client.get('/api/auth/profile').status_code == 401
    assert client.post('/api/auth/login', json=LOGIN).status_code == 200
    assert client.post('/api/auth/logout').status_code == 200
    assert client.cookies.get(auth.SESSION_COOKIE) is None
    with db() as connection:
        assert connection.execute('SELECT COUNT(*) FROM sessions').fetchone()[0] == 0


def test_attempt_limits_resend_and_expiration(studio, monkeypatch):
    _, client, db, sent = studio
    with monkeypatch.context() as patch:
        patch.setattr(auth.secrets, 'randbelow', lambda upper: 123456)
        assert client.post('/api/auth/register', json=REGISTRATION).status_code == 202
    assert client.post('/api/auth/resend-code').status_code == 429
    for _ in range(auth.CODE_ATTEMPTS):
        assert client.post('/api/auth/verify-email', json={'code': '000000'}).status_code == 400
    assert client.post('/api/auth/verify-email', json={'code': '123456'}).status_code == 429
    with db() as connection:
        connection.execute('UPDATE email_verifications SET sent_at=?', (time.time() - 61,))
    monkeypatch.setattr(auth.secrets, 'randbelow', lambda upper: 654321)
    assert client.post('/api/auth/resend-code').status_code == 202
    assert sent[-1] == (EMAIL, '654321', 10)
    assert client.post('/api/auth/verify-email', json={'code': '123456'}).status_code == 400
    with db() as connection:
        connection.execute('UPDATE email_verifications SET expires=?', (time.time() - 1,))
    assert client.get('/api/auth/verification').status_code == 400
    assert client.post('/api/auth/verify-email', json={'code': '654321'}).status_code == 400
    assert client.get('/api/auth/profile').status_code == 401


def test_unavailable_gmail_leaves_no_account(studio, monkeypatch):
    app, client, db, sent = studio
    monkeypatch.delenv('MEDIAFORGE_SMTP_HOST')
    response = client.post('/api/auth/register', json=REGISTRATION)
    assert response.status_code == 503
    assert '-m backend.mail' in response.json()['detail']
    with TestClient(app) as visitor:
        response = visitor.post('/api/auth/register', json=REGISTRATION)
        assert response.status_code == 503
        assert response.json()['detail'] == 'We could not send a verification code right now. Please try again later.'
    monkeypatch.setenv('MEDIAFORGE_SMTP_HOST', 'smtp.example.com')

    def failed_delivery(*args):
        raise mail.MailUnavailable('Mail unavailable')

    monkeypatch.setattr(auth, 'send_verification', failed_delivery)
    assert client.post('/api/auth/register', json=REGISTRATION).status_code == 503
    assert client.get('/api/auth/profile').status_code == 401
    assert not sent
    with db() as connection:
        assert connection.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0
        assert connection.execute('SELECT COUNT(*) FROM email_verifications').fetchone()[0] == 0


def test_legacy_account_keeps_identity_and_role(studio, monkeypatch):
    app, client, db, sent = studio
    salt = '4e690076bbc7669731ae993d79f576a6'
    legacy = f'{salt}:{auth.password_digest(PASSWORD, salt, legacy=True)}'
    with db() as connection:
        connection.execute("INSERT INTO users VALUES('existing', ?, 'Creator', ?, 'admin', NULL)", (EMAIL, legacy))
    monkeypatch.delenv('MEDIAFORGE_SMTP_HOST')
    assert client.post('/api/auth/login', json=LOGIN).json()['id'] == 'existing'
    old_token = client.cookies.get(auth.SESSION_COOKIE)
    monkeypatch.setenv('MEDIAFORGE_SMTP_HOST', 'smtp.example.com')
    assert client.get('/api/auth/profile').status_code == 401
    assert client.post('/api/auth/login', json=LOGIN).status_code == 202
    account = client.post('/api/auth/verify-email', json={'code': sent[-1][1]}).json()
    assert account == {'id': 'existing', 'email': EMAIL, 'name': 'Creator', 'role': 'admin'}
    with db() as connection:
        row = connection.execute("SELECT * FROM users WHERE id='existing'").fetchone()
        assert row['email_verified_at'] > 0 and row['password'].startswith('scrypt$')
    with TestClient(app) as other:
        other.cookies.set(auth.SESSION_COOKIE, old_token)
        assert other.get('/api/auth/profile').status_code == 401


def test_gmail_starttls_envelope(monkeypatch):
    monkeypatch.setenv('MEDIAFORGE_SMTP_HOST', 'smtp.gmail.com')
    monkeypatch.setenv('MEDIAFORGE_SMTP_PORT', '587')
    monkeypatch.setenv('MEDIAFORGE_SMTP_USERNAME', 'sender@gmail.com')
    monkeypatch.setenv('MEDIAFORGE_SMTP_APP_PASSWORD', 'fake test password')
    monkeypatch.delenv('MEDIAFORGE_SMTP_FROM', raising=False)
    smtp = MagicMock()
    monkeypatch.setattr(mail.smtplib, 'SMTP', lambda *args, **kwargs: smtp)
    mail.send_verification(EMAIL, '123456', 10)
    connection = smtp.__enter__.return_value
    assert [call[0] for call in connection.method_calls] == ['ehlo', 'starttls', 'ehlo', 'login', 'send_message']
    connection.login.assert_called_once_with('sender@gmail.com', 'faketestpassword')
    message = connection.send_message.call_args.args[0]
    assert message['From'] == 'sender@gmail.com' and message['To'] == EMAIL
    assert '123456' in message.get_content()


@pytest.mark.parametrize('gmail_accepts', [True, False])
def test_gmail_setup_saves_settings_only_after_login(tmp_path, monkeypatch, capsys, gmail_accepts):
    path = tmp_path / '.env'
    path.write_text('UNRELATED_SETTING=keep\n', encoding='utf-8')
    monkeypatch.setattr(mail, '__file__', str(tmp_path / 'backend' / 'mail.py'))
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: True)
    monkeypatch.setattr('builtins.input', lambda prompt: 'sender@gmail.com')
    monkeypatch.setattr(getpass, 'getpass', lambda prompt: 'abcd efgh ijkl mnop')
    smtp = MagicMock()
    monkeypatch.setattr(mail.smtplib, 'SMTP', lambda *args, **kwargs: smtp)
    client = smtp.__enter__.return_value
    if not gmail_accepts:
        client.login.side_effect = mail.smtplib.SMTPAuthenticationError(535, b'Bad credentials')

    assert mail.configure_gmail() == (0 if gmail_accepts else 1)
    client.login.assert_called_once_with('sender@gmail.com', 'abcdefghijklmnop')
    client.send_message.assert_not_called()
    settings = dotenv_values(path)
    assert settings['UNRELATED_SETTING'] == 'keep'
    assert settings.get('MEDIAFORGE_SMTP_APP_PASSWORD') == ('abcdefghijklmnop' if gmail_accepts else None)
    assert 'abcdefghijklmnop' not in capsys.readouterr().out
