import os
import smtplib
import ssl
from contextlib import contextmanager
from email.message import EmailMessage


class MailUnavailable(RuntimeError):
    pass


def smtp_enabled():
    return all(os.getenv(key, '').strip() for key in (
        'MEDIAFORGE_SMTP_HOST', 'MEDIAFORGE_SMTP_USERNAME', 'MEDIAFORGE_SMTP_APP_PASSWORD',
    ))


@contextmanager
def smtp_connection(host, port, username, password):
    context = ssl.create_default_context()
    if port == 465:
        connection = smtplib.SMTP_SSL(host, port, timeout=15, context=context)
    elif port == 587:
        connection = smtplib.SMTP(host, port, timeout=15)
    else:
        raise ValueError('Use SMTP port 465 or 587')
    with connection as client:
        if port == 587:
            client.ehlo()
            client.starttls(context=context)
            client.ehlo()
        client.login(username, password)
        yield client


def send_verification(email, code, minutes):
    host = os.getenv('MEDIAFORGE_SMTP_HOST', '').strip()
    username = os.getenv('MEDIAFORGE_SMTP_USERNAME', '').strip()
    password = os.getenv('MEDIAFORGE_SMTP_APP_PASSWORD', '').replace(' ', '')
    sender = os.getenv('MEDIAFORGE_SMTP_FROM', '').strip() or username
    if not all((host, username, password, sender)):
        raise MailUnavailable('Email delivery is not configured. Set the Gmail SMTP credentials in the local .env file.')
    try:
        port = int(os.getenv('MEDIAFORGE_SMTP_PORT', '587'))
        message = EmailMessage()
        message['From'] = sender
        message['To'] = email
        message['Subject'] = 'Your MediaForge verification code'
        message.set_content(
            f'Your MediaForge verification code is {code}.\n\n'
            f'It expires in {minutes} minutes. Enter it in the browser that requested it. '
            'If you did not request it, you can ignore this email.\n'
        )
        with smtp_connection(host, port, username, password) as client:
            client.send_message(message)
    except (OSError, ValueError) as exc:
        raise MailUnavailable('Verification email could not be sent. Check the Gmail SMTP settings and try again.') from exc


def configure_gmail():
    import sys
    from getpass import getpass
    from pathlib import Path

    from dotenv import set_key
    from email_validator import EmailNotValidError, validate_email

    if not sys.stdin.isatty():
        print('Open PowerShell in the project folder and run this command in that terminal.')
        return 1

    print('Set up the Gmail account MediaForge will use to send verification codes.')
    print('Create a Google App Password at https://myaccount.google.com/apppasswords.')
    try:
        username = validate_email(input('Sender Gmail address: ').strip(), check_deliverability=False,
                                  allow_smtputf8=False).ascii_email
        password = ''.join(getpass('Google App Password (hidden): ').split())
    except EmailNotValidError:
        print('Enter a complete sender email address.')
        return 1
    except (EOFError, KeyboardInterrupt):
        print('\nGmail setup canceled.')
        return 1
    if len(password) != 16:
        print('Enter the 16-character App Password generated in your Google Account.')
        return 1

    host, port = 'smtp.gmail.com', 587
    try:
        with smtp_connection(host, port, username, password):
            pass
    except smtplib.SMTPAuthenticationError:
        print('Gmail rejected the login. Check the sender address and its Google App Password.')
        return 1
    except OSError:
        print('Could not connect securely to Gmail SMTP. Check your internet connection and try again.')
        return 1

    path = Path(__file__).resolve().parents[1] / '.env'
    try:
        set_key(path, 'MEDIAFORGE_SMTP_HOST', host)
        set_key(path, 'MEDIAFORGE_SMTP_PORT', str(port))
        set_key(path, 'MEDIAFORGE_SMTP_USERNAME', username)
        set_key(path, 'MEDIAFORGE_SMTP_APP_PASSWORD', password)
    except OSError:
        print('Gmail accepted the login, but MediaForge could not write the local .env file.')
        return 1
    print('Gmail accepted the login. Restart MediaForge, then try creating the account again.')
    return 0


if __name__ == '__main__':
    raise SystemExit(configure_gmail())
