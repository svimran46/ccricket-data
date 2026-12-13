import os
import re
import json
import time
import html
import requests
from datetime import datetime
from zoneinfo import ZoneInfo

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHANNEL_ID = os.getenv("TELEGRAM_CHANNEL_ID", "@sportzfyplay")
HISTORY_FILE = "posted_matches.json"
# Telegram posting is OFF unless TELEGRAM_ENABLED=true (the channel is currently blocked by Telegram).
TELEGRAM_ENABLED = os.getenv("TELEGRAM_ENABLED", "false").strip().lower() in ("true", "1", "yes")
SITE_URL = os.getenv("SITE_URL", "https://sportzfylive.com").rstrip("/")

# Timezone that the site uses for matchDate/startTime.
# Verified: UEFA qualifiers (20:45 CEST kick-off) are listed as 19:45 -> UK time.
# Europe/London handles GMT/BST daylight saving automatically.
SOURCE_TZ = ZoneInfo(os.getenv("SOURCE_TIMEZONE", "Europe/London"))

# Capital-city timezones shown in each post (flag, capital, IANA zone)
DISPLAY_TIMEZONES = [
    ("🇧🇩", "Dhaka", "Asia/Dhaka"),
    ("🇮🇳", "New Delhi", "Asia/Kolkata"),
    ("🇺🇸", "Washington DC", "America/New_York"),
    ("🇮🇩", "Jakarta", "Asia/Jakarta"),
    ("🇳🇬", "Abuja", "Africa/Lagos"),
    ("🇸🇬", "Singapore", "Asia/Singapore"),
]

ALLOWED_SPORTS = {"football", "soccer", "cricket"}

SPORT_META = {
    "football": {
        "emoji": "⚽",
        "title": "Football Live",
        "category_url": f"{SITE_URL}/sports/football",
        "tags": "#Football #LiveStream #SportzfyPlay"
    },
    "soccer": {
        "emoji": "⚽",
        "title": "Football Live",
        "category_url": f"{SITE_URL}/sports/football",
        "tags": "#Football #LiveStream #SportzfyPlay"
    },
    "cricket": {
        "emoji": "🏏",
        "title": "Cricket Live",
        "category_url": f"{SITE_URL}/sports/cricket",
        "tags": "#Cricket #LiveStream #SportzfyPlay"
    }
}

def get_watch_url(match):
    """Build the /watch?v=... player link for the match."""
    slug = str(match.get("slug") or match.get("id") or "").strip()
    if "watch?v=" in slug:
        video_id = slug.split("watch?v=")[-1]
        return f"{SITE_URL}/watch?v={video_id}"
    for prefix in ("/matches/", "matches/", "/watch/", "watch/"):
        if slug.startswith(prefix):
            slug = slug[len(prefix):]
    slug = slug.strip("/")
    return f"{SITE_URL}/watch?v={slug}"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

def load_posted():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return set(data)
        except Exception as e:
            print(f"Warning: Could not read history file: {e}")
            return set()
    return set()

def save_posted(posted_set):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(list(posted_set)), f, indent=2)

def get_clean_token():
    token = (BOT_TOKEN or "").strip().strip('"').strip("'")
    if token.lower().startswith("bot"):
        token = token[3:].strip()
    return token

def get_clean_channel():
    channel = (CHANNEL_ID or "").strip().strip('"').strip("'")
    if "t.me/" in channel:
        channel = "@" + channel.split("t.me/")[-1].strip("/")
    # Auto-add '@' if user omitted it on public username (not numeric ID)
    if channel and not channel.startswith("@") and not channel.startswith("-") and not channel.replace("-", "").isdigit():
        channel = "@" + channel
    return channel

def verify_bot():
    token = get_clean_token()
    if not token:
        print("❌ TELEGRAM_BOT_TOKEN is empty!")
        return False
    url = f"https://api.telegram.org/bot{token}/getMe"
    try:
        r = requests.get(url, timeout=15)
        res = r.json()
        if res.get("ok"):
            bot_info = res["result"]
            print(f"🤖 Connected successfully as Bot: @{bot_info.get('username')} ({bot_info.get('first_name')})")
            return True
        else:
            print(f"❌ Telegram Bot Token Invalid! Response: {res}")
            return False
    except Exception as e:
        print(f"❌ Failed to reach Telegram API: {e}")
        return False

def send_telegram_request(endpoint, payload):
    token = get_clean_token()
    url = f"https://api.telegram.org/bot{token}/{endpoint}"
    payload["chat_id"] = get_clean_channel()
    try:
        resp = requests.post(url, json=payload, timeout=25)
        res_json = resp.json()
        if not resp.ok or not res_json.get("ok"):
            print(f"❌ Telegram API Error on {endpoint}: {resp.status_code} - {resp.text}")
            return False
        return True
    except Exception as e:
        print(f"❌ Request Exception on {endpoint}: {e}")
        return False

def format_local_time(dt):
    """Format datetime as e.g. '12:45 AM'."""
    hour = dt.strftime('%I').lstrip('0')
    minute = dt.strftime('%M')
    ampm = dt.strftime('%p')
    return f"{hour}:{minute} {ampm}"

def build_time_block(match_date, start_time):
    """Return compact inline flags & times for all 6 capital cities."""
    try:
        kickoff = datetime.strptime(f"{match_date} {start_time}", "%Y-%m-%d %H:%M").replace(tzinfo=SOURCE_TZ)
    except (ValueError, TypeError):
        if start_time:
            return f"{html.escape(f'{match_date} {start_time}'.strip())}"
        return ""

    items = []
    for flag, label, tz in DISPLAY_TIMEZONES:
        local = kickoff.astimezone(ZoneInfo(tz))
        items.append(f"{flag} {format_local_time(local)}")
    return " · ".join(items)

def post_match_to_telegram(match):
    sport = (match.get("sport") or "").lower().strip()
    meta = SPORT_META.get(sport, {"emoji": "⚽", "title": "Football Live", "tags": "#Football #LiveStream #SportzfyPlay"})

    home = (match.get("homeTeam") or "").strip()
    away = (match.get("awayTeam") or "").strip()
    event_name = (match.get("eventName") or "").strip()

    if not event_name:
        event_name = f"{home} vs {away}".strip() if (home and away) else "Live Match"

    comp = (match.get("competition") or "").strip()
    match_date = (match.get("matchDate") or "").strip()
    start_time = (match.get("startTime") or "").strip()

    # Friendly date, e.g. "06 Oct"
    date_label = ""
    try:
        dt = datetime.strptime(match_date, "%Y-%m-%d")
        date_label = f"{dt.strftime('%d %b')}"
    except Exception:
        date_label = match_date

    time_strip = build_time_block(match_date, start_time)
    watch_url = get_watch_url(match)

    safe_name = html.escape(str(event_name))
    safe_comp = html.escape(str(comp)) if comp else ""

    caption = f"{meta['emoji']} <b>{safe_name}</b>\n"
    if safe_comp:
        caption += f"🏆 <i>{safe_comp}</i>\n"

    caption += "\n"
    if date_label and time_strip:
        caption += f"📅 <b>{date_label}</b> · {time_strip}\n\n"
    elif time_strip:
        caption += f"🕒 {time_strip}\n\n"

    caption += (
        f"🔗 <a href=\"{watch_url}\"><b>Click Here to Stream Live</b></a>\n\n"
        f"{meta['tags']}"
    )

    poster = match.get("poster")
    if poster and str(poster).startswith("http"):
        print(f"Attempting sendPhoto for: {event_name or f'{home} vs {away}'}")
        success = send_telegram_request("sendPhoto", {
            "chat_id": get_clean_channel(),
            "photo": poster,
            "caption": caption,
            "parse_mode": "HTML"
        })
        if success:
            return True
        print(f"Photo failed, falling back to sendMessage for: {event_name or f'{home} vs {away}'}")

    # Fallback to sendMessage (text only)
    return send_telegram_request("sendMessage", {
        "chat_id": get_clean_channel(),
        "text": caption,
        "parse_mode": "HTML",
        "disable_web_page_preview": False
    })

# ---------------------------------------------------------------- DISCORD ---

# Never hardcode this. Set DISCORD_WEBHOOK_URL in the environment / GitHub secrets.
DISCORD_WEBHOOK_URL = (os.getenv("DISCORD_WEBHOOK_URL") or "").strip().strip('"').strip("'")
DISCORD_COLORS = {"football": 0x1ED760, "soccer": 0x1ED760, "cricket": 0x3B82F6}

def send_discord_webhook(payload, retries=3):
    """POST to the Discord webhook, honouring Discord's 429 rate-limit retry_after."""
    for attempt in range(retries):
        try:
            resp = requests.post(f"{DISCORD_WEBHOOK_URL}?wait=true", json=payload, timeout=25)
        except Exception as e:
            print(f"❌ Discord request exception: {e}")
            return False
        if resp.status_code == 429:
            try:
                wait = float(resp.json().get("retry_after", 2))
            except Exception:
                wait = 2.0
            print(f"⏳ Discord rate limited, retrying in {wait:.1f}s")
            time.sleep(wait + 0.5)
            continue
        if resp.ok:
            return True
        print(f"❌ Discord API Error: {resp.status_code} - {resp.text}")
        return False
    return False

def _discord_match_line(match):
    """One line of the combined card: kick-off time (in each viewer's own timezone) + linked match name."""
    home = match.get("homeTeam") or ""
    away = match.get("awayTeam") or ""
    name = match.get("eventName") or (f"{home} vs {away}" if (home and away) else "Live Match")
    name = name.replace("[", "(").replace("]", ")")  # keep the markdown link intact
    watch_url = get_watch_url(match)
    match_date = match.get("matchDate") or ""
    start_time = match.get("startTime") or ""
    try:
        kickoff = datetime.strptime(f"{match_date} {start_time}", "%Y-%m-%d %H:%M").replace(tzinfo=SOURCE_TZ)
        unix = int(kickoff.timestamp())
        # Discord renders <t:...> in every viewer's OWN local time automatically
        return unix, f"**<t:{unix}:t>** <t:{unix}:R> · [{name}]({watch_url})"
    except (ValueError, TypeError):
        when = f"{match_date} {start_time}".strip() or "Time TBA"
        return float("inf"), f"⏰ {when} · [{name}]({watch_url})"

DISCORD_CARD_CHARS = 3900  # embed description limit is 4096; keep headroom

def post_matches_to_discord(items):
    """Post new matches as combined list cards (one card per sport, split only if it gets too long).

    items: list of (history_key, match). Returns (posted_keys, failed_keys).
    """
    by_sport = {}
    for key, match in items:
        sport = (match.get("sport") or "").lower().strip()
        sport = "football" if sport == "soccer" else sport
        sort_key, line = _discord_match_line(match)
        by_sport.setdefault(sport, []).append((sort_key, line, key))

    posted_keys, failed_keys = [], []
    for sport, rows in by_sport.items():
        rows.sort(key=lambda r: r[0])
        meta = SPORT_META.get(sport, {"emoji": "🏆", "title": "Sports Live"})
        category_url = meta.get("category_url", f"{SITE_URL}/sports")

        # Split into cards that fit Discord's embed description limit
        chunks, current, size = [], [], 0
        for _, line, key in rows:
            if current and size + len(line) + 1 > DISCORD_CARD_CHARS:
                chunks.append(current)
                current, size = [], 0
            current.append((line, key))
            size += len(line) + 1
        if current:
            chunks.append(current)

        for i, chunk in enumerate(chunks, 1):
            count = len(rows)
            title = f"{meta['emoji']} {meta['title']}: {count} new match{'es' if count != 1 else ''}"
            if len(chunks) > 1:
                title += f" ({i}/{len(chunks)})"
            description = "\n".join(line for line, _ in chunk)
            description += f"\n\n▶️ **[All {meta['title']} streams in HD]({category_url})**"
            embed = {
                "title": title[:256],
                "url": category_url,
                "description": description[:4096],
                "color": DISCORD_COLORS.get(sport, 0xFACC15),
                "footer": {"text": "SportzfyPlay • Free Live Sports • times shown in your local time"},
            }
            ok = send_discord_webhook({
                "username": "SportzfyPlay",
                "embeds": [embed],
                "allowed_mentions": {"parse": []},  # never ping @everyone/@here by accident
            })
            keys = [key for _, key in chunk]
            (posted_keys if ok else failed_keys).extend(keys)
            print(f"{'✅' if ok else '❌'} [Discord] {sport} card {i}/{len(chunks)} with {len(chunk)} matches")
            time.sleep(1)
    return posted_keys, failed_keys

ASTRO_PROPS_RE = re.compile(r'<astro-island\b[^>]*?\bprops="([^"]*)"', re.S)

def _astro_decode(value):
    """Decode Astro's island-prop serialization: every value is [type, payload].
    type 0 = plain value / object, type 1 = array of serialized values."""
    if isinstance(value, list) and len(value) == 2 and isinstance(value[0], int):
        kind, payload = value
        if kind == 1 and isinstance(payload, list):
            return [_astro_decode(v) for v in payload]
        return _astro_decode(payload)
    if isinstance(value, dict):
        return {k: _astro_decode(v) for k, v in value.items()}
    return value

def _collect_matches(node, out):
    """Walk decoded props and collect every object that looks like a match."""
    if isinstance(node, dict):
        if node.get("slug") and node.get("sport") and ("eventName" in node or "homeTeam" in node):
            out.append(node)
            return
        for v in node.values():
            _collect_matches(v, out)
    elif isinstance(node, list):
        for v in node:
            _collect_matches(v, out)

def fetch_page_matches(url):
    matches = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        print(f"GET {url} -> Status {resp.status_code}")
        if not resp.ok:
            return matches
        for raw in ASTRO_PROPS_RE.findall(resp.content.decode("utf-8", errors="replace")):
            try:
                props = _astro_decode(json.loads(html.unescape(raw)))
            except ValueError:
                continue
            _collect_matches(props, matches)
        print(f"Found {len(matches)} raw matches in {url}")
    except Exception as e:
        print(f"Error fetching {url}: {e}")
    return matches

def main():
    if TELEGRAM_ENABLED:
        if not BOT_TOKEN:
            raise SystemExit("❌ ERROR: TELEGRAM_BOT_TOKEN secret is not set in GitHub repository secrets!")
        if not CHANNEL_ID:
            raise SystemExit("❌ ERROR: TELEGRAM_CHANNEL_ID secret is not set in GitHub repository secrets!")
        if not verify_bot():
            raise SystemExit("❌ ERROR: Could not connect to Telegram bot! Check your TELEGRAM_BOT_TOKEN in GitHub secrets.")
        print(f"🎯 Target channel: {get_clean_channel()}")
    else:
        print("📴 Telegram posting: disabled (set TELEGRAM_ENABLED=true to turn it back on)")
    posted = load_posted()
    print(f"Currently remembered matches: {len(posted)}")

    all_found = []
    all_found.extend(fetch_page_matches(f"{SITE_URL}/"))
    all_found.extend(fetch_page_matches(f"{SITE_URL}/schedule"))

    # De-duplicate matches
    unique_matches = {}
    for m in all_found:
        key = m.get("slug") or m.get("id")
        if key and key not in unique_matches:
            unique_matches[key] = m

    print(f"Total unique matches scraped: {len(unique_matches)}")
    if not unique_matches:
        raise SystemExit(f"❌ ERROR: Scraped 0 matches from {SITE_URL} - the site is down or its page layout changed.")

    new_posts = 0
    errors = 0
    discord_queue = []
    discord_enabled = DISCORD_WEBHOOK_URL.startswith("https://")
    print(f"💬 Discord posting: {'ENABLED' if discord_enabled else 'disabled (DISCORD_WEBHOOK_URL not set)'}")
    if not TELEGRAM_ENABLED and not discord_enabled:
        raise SystemExit("❌ ERROR: Telegram is disabled and DISCORD_WEBHOOK_URL is not set - nowhere to post.")

    FORCE_REPOST = os.getenv("FORCE_REPOST", "false").lower() in ("true", "1", "yes")
    TARGET_MATCH = os.getenv("TARGET_MATCH", "").strip()
    if FORCE_REPOST:
        print("⚠️ FORCE_REPOST is active: skipping anti-duplicate check for current matches!")
    if TARGET_MATCH:
        print(f"🎯 TARGET_MATCH filter is active: only targeting '{TARGET_MATCH}'")

    for key, match in unique_matches.items():
        sport = (match.get("sport") or "").lower().strip()

        # Only Football and Cricket
        if sport not in ALLOWED_SPORTS:
            continue

        # If user specified a specific match slug/video ID/URL, only process that one
        if TARGET_MATCH:
            slug = str(match.get("slug") or match.get("id") or "").strip()
            watch_url = get_watch_url(match)
            if TARGET_MATCH not in (key, slug, watch_url) and TARGET_MATCH not in slug:
                continue

        # History keys: plain slug = Telegram (kept for backward compatibility), "discord:<slug>" = Discord
        if TELEGRAM_ENABLED and (FORCE_REPOST or key not in posted):
            print(f"🚀 [Telegram] Posting {sport.upper()} match: {match.get('eventName')} ({key})")
            if post_match_to_telegram(match):
                posted.add(key)
                new_posts += 1
                print(f"✅ [Telegram] Posted {key}")
                time.sleep(2)  # anti-flood
            else:
                errors += 1
                print(f"❌ [Telegram] Failed {key}")

        discord_key = f"discord:{key}"
        if discord_enabled and (FORCE_REPOST or discord_key not in posted):
            discord_queue.append((discord_key, match))

    # Discord: all new matches go out together as one combined card per sport
    if discord_queue:
        print(f"🚀 [Discord] Posting {len(discord_queue)} new matches as combined card(s)")
        sent, failed = post_matches_to_discord(discord_queue)
        posted.update(sent)
        new_posts += len(sent)
        errors += len(failed)

    print(f"Finished. Posted {new_posts} new messages. Errors: {errors}")
    save_posted(posted)

    # Automatically keep #site-status up to date in Discord
    try:
        from site_status_checker import update_status
        print("🌐 Updating Discord #site-status card...")
        update_status()
    except Exception as e:
        print(f"Note: Site status update skipped: {e}")

    if errors > 0 and new_posts == 0:
        raise RuntimeError(f"Failed to post {errors} messages. Check the error logs above for details.")

if __name__ == "__main__":
    main()
