"""Two small additions to For You posts for app 2.3.76, each behind a switch
that starts OFF:

"why_labels": a short, honest line saying why a post is in the feed. Only
what Wano actually knows: which source picked it. Recombee doesn't say why it
picks something, so its picks are only ever "Suggested for you".

"follow_nudge": `nudge_ok` says the app may offer "You keep watching @name ·
Follow" on this post. Only for a signed-in viewer who doesn't follow the
creator yet, never on their own posts, and never for a creator who isn't a
known adult (birthday known, 18+): adults are never prompted to follow teens.
The app decides when (after 2 watched posts from the same creator).
"""

from typing import Optional

WHY_SWITCH = "why_labels"
NUDGE_SWITCH = "follow_nudge"

COUNTRY_NAMES = {
    "UG": "Uganda", "KE": "Kenya", "TZ": "Tanzania", "RW": "Rwanda", "BI": "Burundi", "SS": "South Sudan",
    "ET": "Ethiopia", "SO": "Somalia", "CD": "DR Congo", "CG": "Congo", "NG": "Nigeria", "GH": "Ghana",
    "CM": "Cameroon", "CI": "Côte d'Ivoire", "SN": "Senegal", "ML": "Mali", "BF": "Burkina Faso", "NE": "Niger",
    "BJ": "Benin", "TG": "Togo", "LR": "Liberia", "SL": "Sierra Leone", "GN": "Guinea", "GM": "Gambia",
    "ZA": "South Africa", "ZW": "Zimbabwe", "ZM": "Zambia", "MW": "Malawi", "MZ": "Mozambique", "BW": "Botswana",
    "NA": "Namibia", "AO": "Angola", "LS": "Lesotho", "SZ": "Eswatini", "MG": "Madagascar", "EG": "Egypt",
    "MA": "Morocco", "DZ": "Algeria", "TN": "Tunisia", "SD": "Sudan", "ER": "Eritrea", "DJ": "Djibouti",
    "GB": "the UK", "US": "the USA", "CA": "Canada",
}


def why(source: Optional[str], video_country: Optional[str], viewer_country: Optional[str]) -> Optional[str]:
    if source == "following":
        return "From someone you follow"
    if source == "local":
        return "Popular near you"
    if source == "trending":
        vc = (video_country or "").upper()
        if vc and vc == (viewer_country or "").upper() and vc in COUNTRY_NAMES:
            return f"Popular in {COUNTRY_NAMES[vc]}"
        return "Popular on Wano"
    if source == "fresh":
        return "New on Wano"
    if source == "personal" or source == "popular":
        return "Suggested for you"
    if source == "boost":
        return "Boosted post"
    return None          # "featured" (the post they opened) and anything unknown: no label


def nudge_ok(creator: Optional[dict], creator_id: str, viewer: Optional[str], following: set) -> bool:
    from app.services import show_me
    if not viewer or creator_id == viewer or creator_id in following:
        return False
    return show_me.adult(creator)
