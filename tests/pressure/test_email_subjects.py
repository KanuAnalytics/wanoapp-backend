"""Code emails put the code first in the subject, so it shows in the phone
notification even when Gmail files the email under Updates."""
import asyncio

from app.services.email_service import EmailService


class _Resp:
    status_code = 202


def _service(sent):
    s = EmailService.__new__(EmailService)
    s.is_configured = True
    from sendgrid.helpers.mail import Email
    s.from_email = Email("mailer@wanoafrica.com", "Wano Team")

    class _SG:
        def send(self, mail):
            sent.append(mail.get())
            return _Resp()
    s.sg = _SG()
    return s


def test_ES1_registration_subject_starts_with_code():
    sent = []
    ok, code = asyncio.run(_service(sent).send_registration_otp("a@example.com", otp="482913"))
    assert ok and code == "482913"
    assert sent[0]["subject"] == "482913 is your Wano verification code"


def test_ES2_reset_subject_starts_with_code():
    sent = []
    ok, code = asyncio.run(_service(sent).send_password_reset_otp("a@example.com", "amina", otp="105277"))
    assert ok and code == "105277"
    assert sent[0]["subject"] == "105277 is your Wano password reset code"


def test_ES3_sign_in_subject_unchanged():
    sent = []
    ok, _ = asyncio.run(_service(sent).send_login_code("a@example.com", "amina", otp="771204"))
    assert ok
    assert sent[0]["subject"] == "771204 is your Wano sign-in code"
