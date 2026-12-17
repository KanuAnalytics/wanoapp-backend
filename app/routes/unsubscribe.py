"""/unsubscribe/<token>: stop Wano's update emails (winback_send.py).

GET shows a page with one button (so link checkers in mail systems can't
unsubscribe people by just opening the link); POST does it. Mail apps' own
"Unsubscribe" (List-Unsubscribe-Post: One-Click) POSTs here directly.
Account emails (sign-in codes, password resets) are never affected.
"""

from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.core.database import get_database
from app.services import winback_send

router = APIRouter()

_PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Wano emails</title></head>
<body style="margin:0;background:#f4f6f5;font-family:Arial,Helvetica,sans-serif;color:#111">
<div style="max-width:440px;margin:60px auto;padding:28px 22px;background:#fff;border-radius:18px;text-align:center">
<p style="font-size:24px;font-weight:bold;color:#176C4B;margin:0 0 14px">Wano</p>{body}</div></body></html>"""


def _page(body: str, code: int = 200) -> HTMLResponse:
    return HTMLResponse(_PAGE.replace("{body}", body), status_code=code,
                        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


@router.get("/unsubscribe/{token}", include_in_schema=False)
async def ask(token: str):
    if len(token) > 80:
        return _page("<p>This link isn't right.</p>", 404)
    t = escape(token, quote=True)
    return _page(f"""<p>Stop update emails from Wano?</p>
<form method="post" action="/unsubscribe/{t}"><button type="submit"
style="background:#176C4B;color:#fff;border:0;border-radius:24px;padding:14px 26px;font-size:16px;font-weight:bold">Unsubscribe</button></form>
<p style="font-size:13px;color:#777;margin-top:18px">You'll still get sign-in codes you ask for.</p>""")


@router.post("/unsubscribe/{token}", include_in_schema=False)
async def do(token: str, request: Request):
    if not await winback_send.unsubscribe(get_database(), token):
        return _page("<p>This link isn't right. Reply to any Wano email and we'll take you off the list.</p>", 404)
    return _page("<p>Done. You won't get update emails from Wano any more.</p>"
                 "<p style='font-size:13px;color:#777'>You'll still get sign-in codes you ask for.</p>")
