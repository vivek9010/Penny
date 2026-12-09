import os
import smtplib
from email.message import EmailMessage


def mailer_is_configured() -> bool:
    return bool(os.getenv('SMTP_HOST') and os.getenv('SMTP_FROM_EMAIL'))


def send_account_email(recipient: str, purpose: str, url: str) -> None:
    host = os.getenv('SMTP_HOST')
    sender = os.getenv('SMTP_FROM_EMAIL')
    if not host or not sender:
        raise RuntimeError('SMTP is not configured')
    reset = purpose == 'reset_password'
    subject = 'Reset your Penny password' if reset else 'Verify your Penny email'
    action = 'reset your password' if reset else 'verify your email address'
    expiry = '30 minutes' if reset else '24 hours'
    message = EmailMessage()
    message['Subject'] = subject
    message['From'] = sender
    message['To'] = recipient
    message.set_content(f'Use this link to {action}:\n\n{url}\n\nThis link expires in {expiry}. If you did not request this, you can ignore this email.')
    port = int(os.getenv('SMTP_PORT', '587'))
    username = os.getenv('SMTP_USERNAME')
    password = os.getenv('SMTP_PASSWORD')
    with smtplib.SMTP(host, port, timeout=15) as smtp:
        smtp.ehlo()
        if os.getenv('SMTP_USE_TLS', 'true').lower() == 'true':
            smtp.starttls()
            smtp.ehlo()
        if username:
            smtp.login(username, password or '')
        smtp.send_message(message)
