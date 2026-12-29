"""
Ένας έλεγχος του excapper ανά εκτέλεση (για GitHub Actions).
TOKEN και CHAT_ID διαβάζονται από τα Secrets του repository.
"""
import html
import json
import logging
import os
import re
import sys
import time
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright

# ===== ΡΥΘΜΙΣΕΙΣ =====
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
URL = "https://dev.excapper.com/?action=dropping_odds"
KEYWORDS = re.compile(
    r"\b(over|under|half[\s\-]*time|halftime|1st half|first half|2nd half|second half|ht)\b",
    re.IGNORECASE,
)
MIN_MONEY = 10000  # ειδοποίηση μόνο πάνω από αυτό το ποσό (€)
# ======================

FOLDER = Path(__file__).resolve().parent
SEEN_FILE = FOLDER / "seen.json"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

# Διαβάζει τον πίνακα που έχει στήλη "Market"
READ_TABLE_JS = """
() => {
  for (const table of document.querySelectorAll('table')) {
    const heads = [...table.querySelectorAll('th')].map(h => h.innerText.trim());
    if (!heads.includes('Market')) continue;
    const rows = [...table.querySelectorAll('tr')]
      .map(tr => [...tr.querySelectorAll('td')].map(td => td.innerText.trim()))
      .filter(cells => cells.length > 0);
    return { heads, rows };
  }
  return null;
}
"""


def parse_money(text):
    """'12 500 €', '12,500', '12.500', '12.5K' -> 12500.0"""
    t = re.sub(r"[^0-9.,KMkm]", "", text)
    factor = 1
    if t[-1:].lower() in ("k", "m"):
        factor = 1000 if t[-1].lower() == "k" else 1000000
        t = t[:-1]
    # διαχωριστικό με 1-2 ψηφία στο τέλος = δεκαδικά
    decimals = re.search(r"[.,](\d{1,2})$", t)
    if decimals:
        t = t[: decimals.start()]
    digits = re.sub(r"\D", "", t)
    if not digits:
        return 0.0
    value = float(digits)
    if decimals:
        value += float("0." + decimals.group(1))
    return value * factor


def send_telegram(text):
    """Επιστρέφει True μόνο αν το μήνυμα στάλθηκε."""
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            data={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"},
            timeout=20,
        )
        if r.ok:
            return True
        logging.error("Telegram: %s %s", r.status_code, r.text)
    except requests.RequestException as e:
        # Δεν γράφουμε το e, γιατί περιέχει το token
        logging.error("Telegram: πρόβλημα σύνδεσης (%s)", type(e).__name__)
    return False


def read_rows(browser):
    page = browser.new_page()
    try:
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(10000)  # χρόνος να φορτώσουν τα δεδομένα
        data = page.evaluate(READ_TABLE_JS)
    finally:
        page.close()
    if data is None:
        raise RuntimeError("Δεν βρέθηκε ο πίνακας στη σελίδα")
    rows = []
    for cells in data["rows"]:
        if any("No notifications" in c for c in cells):
            continue
        rows.append(dict(zip(data["heads"], cells)))
    return rows


def load_seen():
    try:
        return json.loads(SEEN_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def save_seen(seen):
    SEEN_FILE.write_text(json.dumps(seen[-5000:], ensure_ascii=False), encoding="utf-8")


def check(browser, seen):
    rows = read_rows(browser)
    matches = [
        r for r in rows
        if KEYWORDS.search(r.get("Market", ""))
        and parse_money(r.get("Money", "")) > MIN_MONEY
    ]
    if rows:
        logging.info("Δείγμα στήλης Money: %r", rows[0].get("Money"))
    logging.info("Γραμμές: %d, σχετικές: %d", len(rows), len(matches))

    for row in matches:
        # Νέα πτώση στην απόδοση = νέα ειδοποίηση
        key = "|".join(row.get(k, "") for k in ("League", "Teams", "Market", "Current Odds"))
        if key in seen:
            continue
        e = {k: html.escape(v) for k, v in row.items()}
        message = (
            f"🔔 <b>{e.get('Teams', '')}</b>\n"
            f"🏆 {e.get('League', '')}\n"
            f"📊 {e.get('Market', '')}\n"
            f"📉 {e.get('First Odds', '')} → {e.get('Current Odds', '')} "
            f"({e.get('Change %', '')})\n"
            f"💰 {e.get('Money', '')}\n"
            f"🕒 {e.get('Odds Date', '')}\n"
            f"{URL}"
        )
        if send_telegram(message):
            seen.append(key)
            save_seen(seen)
        time.sleep(1.5)  # όριο ρυθμού του Telegram


def main():
    if "--test" in sys.argv and not send_telegram("✅ Δοκιμή: το Telegram λειτουργεί."):
        sys.exit("Έλεγξε τα Secrets TELEGRAM_TOKEN και TELEGRAM_CHAT_ID.")
    seen = load_seen()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            check(browser, seen)
        finally:
            save_seen(seen)
            browser.close()


if __name__ == "__main__":
    main()
