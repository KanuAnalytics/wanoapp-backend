"""Brands and words Wano never promotes (sponsor cards, sponsored challenges, Order
buttons): betting, loans, crypto, adult. One list, so a gap closed in one place is
closed everywhere. Matches betting brands written as one word (BetKing, SportyBet,
1xBet, Betway) without catching ordinary words with "bet" inside (Alphabet, Better,
Tibet, Bethel)."""

import re

PROMO = re.compile(
    r"(?:\bbet(?:s|ting|tor)?\b|\bbet(?:king|way|pawa|9ja|ika|winner|in|ano)\w*|\w*(?:sporty|1x|22|odi|mozzart|mel|hollywood|premier|gal)bets?\b|"
    r"parimatch|sportpesa|casino|jackpot|\bodds\b|\bloans?\b|crypto|bitcoin|\busdt\b|forex|xxx|\bescort|\bporn)",
    re.I)


def blocked(*texts) -> bool:
    return bool(PROMO.search(" ".join(t for t in texts if isinstance(t, str))))
