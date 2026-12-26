"""momo_payouts (Dec 2026, app 2.3.83): creator payouts straight to mobile money.

TikTok's per-view Creator Rewards don't exist anywhere in Sub-Saharan Africa;
Wano's monthly creator pool (points.py, "earnings" switch) already shares cash
out. This makes the payout side mobile-money native:

- the creator picks their network (MTN MoMo, M-Pesa, Airtel Money, …) from the
  ones in their country, and the number is checked for that country (a Kenyan
  M-Pesa number must be +254…; "07…" is turned into +254 7…);
- staff pay from Wano's own merchant wallet, then mark the payout paid with the
  network's transaction ID, which the creator sees ("Paid · MTN · ref ABC123");
- an export lists waiting payouts by network, so a whole batch can be sent in one
  go from the network's bulk-payment page;
- the same number on several accounts is flagged (often one person farming).
Wano never moves money by itself: a person sends it and records the reference.
"""

import re
from typing import Dict, List, Optional

SWITCH = "momo_payouts"
REF = re.compile(r"^[A-Za-z0-9.\-_/]{4,40}$")

DIAL = {"UG": "256", "KE": "254", "TZ": "255", "RW": "250", "BI": "257", "NG": "234", "GH": "233",
        "CD": "243", "ZM": "260", "MW": "265", "SN": "221", "CI": "225", "CM": "237", "ET": "251",
        "ZA": "27", "SS": "211", "BJ": "229", "TG": "228", "ML": "223", "BF": "226"}
# National number length after the country code.
NATIONAL = {"UG": 9, "KE": 9, "TZ": 9, "RW": 9, "BI": 8, "NG": 10, "GH": 9, "CD": 9, "ZM": 9, "MW": 9,
            "SN": 9, "CI": 10, "CM": 9, "ET": 9, "ZA": 9, "SS": 9, "BJ": 10, "TG": 8, "ML": 8, "BF": 8}
OPERATORS: Dict[str, List[tuple]] = {
    "UG": [("mtn", "MTN Mobile Money"), ("airtel", "Airtel Money")],
    "KE": [("mpesa", "M-Pesa"), ("airtel", "Airtel Money")],
    "TZ": [("mpesa", "M-Pesa"), ("airtel", "Airtel Money"), ("mixx", "Mixx by Yas"), ("halopesa", "HaloPesa")],
    "RW": [("mtn", "MTN MoMo"), ("airtel", "Airtel Money")],
    "BI": [("lumicash", "Lumicash"), ("ecocash", "EcoCash")],
    "NG": [("opay", "OPay"), ("palmpay", "PalmPay"), ("momo_psb", "MoMo PSB")],
    "GH": [("mtn", "MTN MoMo"), ("telecel", "Telecel Cash"), ("at", "AT Money")],
    "CD": [("mpesa", "M-Pesa"), ("airtel", "Airtel Money"), ("orange", "Orange Money")],
    "ZM": [("mtn", "MTN MoMo"), ("airtel", "Airtel Money")],
    "MW": [("airtel", "Airtel Money"), ("mpamba", "TNM Mpamba")],
    "SN": [("orange", "Orange Money"), ("wave", "Wave")],
    "CI": [("orange", "Orange Money"), ("mtn", "MTN MoMo"), ("wave", "Wave"), ("moov", "Moov Money")],
    "CM": [("mtn", "MTN MoMo"), ("orange", "Orange Money")],
    "ET": [("telebirr", "telebirr"), ("mpesa", "M-Pesa")],
    "SS": [("mgurush", "m-Gurush")],
    "BJ": [("mtn", "MTN MoMo"), ("moov", "Moov Money")],
    "TG": [("tmoney", "T-Money"), ("moov", "Moov Money")],
    "ML": [("orange", "Orange Money"), ("moov", "Moov Money")],
    "BF": [("orange", "Orange Money"), ("moov", "Moov Money")],
}


def operators(country: Optional[str]) -> List[dict]:
    return [{"id": i, "name": n} for i, n in OPERATORS.get((country or "").upper(), [])]


def operator_name(country: Optional[str], op: Optional[str]) -> Optional[str]:
    return next((n for i, n in OPERATORS.get((country or "").upper(), []) if i == op), None)


def normalize_number(country: str, raw: str) -> Optional[str]:
    """Digits with the country code: 0772 123 456 in Uganda -> 256772123456. None if it isn't that country's."""
    c = (country or "").upper()
    dial, n = DIAL.get(c), NATIONAL.get(c)
    if not dial or not isinstance(raw, str) or not re.fullmatch(r"[\d\s\-+().]+", raw.strip()):
        return None
    d = re.sub(r"\D", "", raw)
    if d.startswith("00"):
        d = d[2:]
    keeps_zero = c in ("CI", "BJ")         # their 10-digit numbers include the leading 0
    if d.startswith(dial) and len(d) - len(dial) >= n - 1:
        national = d[len(dial):]
        if not keeps_zero and national.startswith("0") and len(national) == n + 1:
            national = national[1:]          # "+256 0772 123 456": people often keep the 0 after the code
    elif d.startswith("0") and not keeps_zero:
        national = d[1:]
    else:
        national = d
    return dial + national if len(national) == n and national.isdigit() else None


def clean_ref(ref) -> Optional[str]:
    t = str(ref or "").strip()
    return t if REF.match(t) else None
