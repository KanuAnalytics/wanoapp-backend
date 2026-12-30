"""Every email Wano sends to people ends with the same safety line (30 Dec 2026, after a fake
"Wano ambassador" site took fees), so a fake "Wano" message asking for money stands out."""
import inspect

from bson import ObjectId

from app.services import email_service as es
from app.services import tv_reports, winback_send as ws
from app.services.email_safety import SAFETY_LINE_HTML, SAFETY_LINE_TEXT
from tests.pressure.conftest import make_user

LINE = "Wano will never ask you for money, and only emails you from @wanoafrica.com."


def test_S1_the_line_says_the_right_thing():
    for s in (SAFETY_LINE_TEXT, SAFETY_LINE_HTML):
        assert LINE in s and "wanoafrica.com/scam-warning" in s
        assert "wano.africa" not in s.replace("wanoafrica", "")  # never names the fake site as ours
    assert 'href="https://wanoafrica.com/scam-warning"' in SAFETY_LINE_HTML


def test_S2_every_code_email_carries_it():
    src = inspect.getsource(es.EmailService)
    for fn in ("send_registration_otp", "send_password_reset_otp", "send_login_code"):
        body = inspect.getsource(getattr(es.EmailService, fn))
        assert "{SAFETY_LINE_HTML}" in body, fn
    # the staff-only report notification is not sent to the public, so it doesn't need it
    assert src.count("{SAFETY_LINE_HTML}") == 3


async def test_S3_winback_email_carries_it_and_keeps_the_brand_voice(db):
    uid, _ = await make_user(db, display_name="Amina")
    u = await db.users.find_one({"_id": ObjectId(uid)})
    subject, text, html, unsub = ws.email_parts(u)
    assert LINE in text and LINE in html
    assert "made by us, for us" not in (text + html).lower()
    assert "Home, wherever you are." in text and "Home, wherever you are." in html
    assert unsub in text and unsub in html


async def test_S4_tv_report_carries_it(db):
    from tests.pressure.test_tv_reports import _title
    t = await _title(db)
    rep = await tv_reports.build(db, t, "2026-11")
    subject, text, html = tv_reports.render(rep, "Paul")
    assert LINE in text and LINE in html
