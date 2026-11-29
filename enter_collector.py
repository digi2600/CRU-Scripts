import asyncio
import configparser
import csv
import json
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
from twitchio.ext import commands

# pip install twitchio==2.10.0
# All settings (token, client ID, channel, limits, file names...) live in settings.ini.
# If settings.ini doesn't exist yet, this script creates one for you to fill in.
# For the follower lookups, the account that owns the token must be a moderator of the channel (or the broadcaster).

SCRIPT_DIR = Path(__file__).resolve().parent
SETTINGS_NAME = "settings.ini"

SETTINGS_TEMPLATE = """\
# Shared settings file.
# Every script in this folder (or the folder above it) that reads settings.ini uses the [twitch]
# section, so your token and IDs only ever need updating in one place.
# KEEP THIS FILE PRIVATE: it contains your token. Do not upload it to GitHub (add it to .gitignore).
# On GitHub, keep only settings.example.ini (placeholders) and copy it to settings.ini locally.
#
# Token + Client ID: https://twitchtokengenerator.com
#   Log in as the bot account and request these scopes: chat:read, chat:edit, moderator:read:followers
#   (the bot account must be a moderator of the channel for the follower lookups to work).
# Broadcaster ID: https://www.streamweasels.com/tools/convert-twitch-username-to-user-id/
#
# Lines starting with # are comments. Changes take effect the next time a script is started.

[twitch]
# Access token from twitchtokengenerator.com (with or without the "oauth:" prefix)
token = oauth:xxxxxxxxxxxxxxxxxxxxxxx
# The Client ID that belongs to that token
client_id = xxxxxxxxxxxxxxxxxxxxxxx
# The bot account's name (lowercase)
nick = insider46_og
# The channel to watch (lowercase, no #)
channel = untouchablecru
# Numeric ID of the channel (needed for follower checks and for the follow date in the log)
broadcaster_id = xxxxxxxx

[enter_collector]
# List of entries (one line per entry; a subscriber's two entries = their name on two lines)
output_file = enter_collector_entries.txt
# Users the bot ignores (managed in chat with !ignore / !unignore)
ignore_file = enter_collector_ignored.txt
# Remembers whether entries were open or closed between runs (written by the bot)
state_file = enter_collector_state.txt
# Spreadsheet-style log (CSV) with details about every entry, for you to review. Open it in Excel/Sheets.
log_file = enter_collector_log.csv
# true = only followers, subscribers, VIPs and mods can enter
check_followers = true
# Maximum TOTAL entries (a subscriber's second entry uses a slot too)
max_count = 100
# Entries allowed per normal user
entries_per_user = 1
# Entries allowed per subscriber (they must type !enter once per entry)
subscriber_entries = 2
# Used only the first time, before enter_collector_state.txt exists: start with entries open?
start_open = true
# Flood protection: seconds before the bot answers the same user again for the same command
user_cooldown = 30
# Flood protection: seconds between any two bot answers of the same kind
global_cooldown = 5
# Seconds a person must wait between !send requests (the Discord DM feature)
send_cooldown = 60

# ---- Suspicious-account flags (these only FLAG entries in the log; nobody is ever blocked by them) ----
# Flag accounts younger than this many days (0 = don't flag on age)
min_account_age_days = 30
# Flag people who followed less than this many hours before entering (0 = off)
min_follow_hours = 24
# Flag people who sent fewer than this many normal chat messages (not commands) while the bot was running (0 = off)
min_chat_messages = 1
# Also flag accounts that still have the default profile picture or an empty bio
flag_profile_signals = true

# ---- Live-only entries ----
# true = people can only !enter while the stream is live (mod commands always work). Needs broadcaster_id.
enter_only_when_live = true
# Optional short reminder added to the end of every successful !enter reply (leave empty for none, keep it short)
enter_blurb =
# Optional reply for viewers who type !help while entries are open (max 400 characters). If empty, they get the
# announce_text below, or a short default if that is empty too. Mods typing !help always get the mod command list.
help_text = Type !enter to join, !slots to see the open spots and !discord to get the link to the offical CRU discord.

# ---- Timed announcement ----
# Posted in chat every announce_minutes, but only if at least announce_min_messages viewer chat messages came in
# since the last one (so a quiet chat isn't spammed). It only runs while entries are open and not full.
# Leave announce_text empty to turn announcements off. {slots} is replaced with the number of open slots.
# One line, max 500 characters. Viewers also get this text when they type !help, unless help_text is set below.
announce_text = CRU 4 Life
announce_minutes = 30
announce_min_messages = 10
# true = only announce while the stream is live (needs broadcaster_id)
announce_only_when_live = true
# Used only the first time (before the state file exists): are announcements on? Mods use !announce on / off
announce_start_on = true

[discord]
# Used by !send to DM the entry list / log to a mod. Leave the placeholder to turn !send off.
# Bot token from https://discord.com/developers/applications (your app -> Bot -> Reset Token).
# KEEP PRIVATE, like the Twitch token.
bot_token = xxxxxxxxxxxxxxxxxxxxxxx

[send_permissions]
# Who may use !send, and which Discord account the files go to.
# Format:  twitch_name = discord_user_id
# The Discord user ID is a long number: in Discord turn on Developer Mode (User Settings > Advanced),
# then right-click the person and choose Copy User ID. It is NOT their Discord username.
# The destination is decided ONLY by this list, never by what someone types in chat.
# Everyone listed must be in the same Discord server as the bot and allow DMs from server members.
# Example (remove the # to use it):
# some_twitch_name = 123456789012345678
"""


# ---------------------------------------------------------------- settings
EXIT_SETTINGS_PROBLEM = 2   # a restart loop (the watchdog .bat) uses this code to know restarting can't help


def fail(message: str):
    """Stop with a settings problem. Exit code 2 tells the watchdog not to keep restarting."""
    print(message, file=sys.stderr)
    sys.exit(EXIT_SETTINGS_PROBLEM)


def load_settings():
    """Read settings.ini (next to this script, or one folder up). Create a template if there isn't one."""
    path = next((p for p in (SCRIPT_DIR / SETTINGS_NAME, SCRIPT_DIR.parent / SETTINGS_NAME) if p.exists()), None)
    if path is None:
        path = SCRIPT_DIR / SETTINGS_NAME
        path.write_text(SETTINGS_TEMPLATE, encoding="utf-8")
        fail(
            f"No {SETTINGS_NAME} found, so I created one here:\n  {path}\n"
            f"Open it, fill in your Twitch details, then run this script again."
        )

    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(path, encoding="utf-8")
    return cfg, path


cfg, SETTINGS_PATH = load_settings()
_problems = []


def _get(section: str, key: str, default=None, kind=str, required=False):
    """Read one setting, collecting problems so they can all be reported at once."""
    if not cfg.has_option(section, key):
        if required:
            _problems.append(f"[{section}] {key} is missing")
        return default
    try:
        if kind is bool:
            return cfg.getboolean(section, key)
        if kind is int:
            return cfg.getint(section, key)
        return cfg.get(section, key).strip()
    except ValueError:
        _problems.append(f"[{section}] {key} has an invalid value: {cfg.get(section, key)!r}")
        return default


def _resolve(name: str) -> Path:
    """File names in settings.ini are relative to this script's folder (absolute paths also work)."""
    p = Path(name)
    return p if p.is_absolute() else SCRIPT_DIR / p


TOKEN = _get("twitch", "token", "", required=True)
CLIENT_ID = _get("twitch", "client_id", "", required=True)
NICK = _get("twitch", "nick", "", required=True).lower()
CHANNEL = _get("twitch", "channel", "", required=True).lower().lstrip("#")
BROADCASTER_ID = _get("twitch", "broadcaster_id", "")

SECTION = "enter_collector"
file_path = _resolve(_get(SECTION, "output_file", "entries.txt"))
ignore_path = _resolve(_get(SECTION, "ignore_file", "ignored.txt"))
state_path = _resolve(_get(SECTION, "state_file", "enter_collector_state.txt"))
log_path = _resolve(_get(SECTION, "log_file", "enter_collector_log.csv"))
CHECK_FOLLOWERS = _get(SECTION, "check_followers", True, bool)
MAX_COUNT = _get(SECTION, "max_count", 100, int)
ENTRIES_PER_USER = _get(SECTION, "entries_per_user", 1, int)
SUBSCRIBER_ENTRIES = _get(SECTION, "subscriber_entries", 2, int)
START_OPEN = _get(SECTION, "start_open", True, bool)
USER_COOLDOWN = _get(SECTION, "user_cooldown", 30, int)
GLOBAL_COOLDOWN = _get(SECTION, "global_cooldown", 5, int)
MIN_ACCOUNT_AGE_DAYS = _get(SECTION, "min_account_age_days", 30, int)
MIN_FOLLOW_HOURS = _get(SECTION, "min_follow_hours", 24, int)
MIN_CHAT_MESSAGES = _get(SECTION, "min_chat_messages", 1, int)
FLAG_PROFILE_SIGNALS = _get(SECTION, "flag_profile_signals", True, bool)
SEND_COOLDOWN = _get(SECTION, "send_cooldown", 60, int)
ENTER_ONLY_WHEN_LIVE = _get(SECTION, "enter_only_when_live", True, bool)
ENTER_BLURB = _get(SECTION, "enter_blurb", "")
HELP_TEXT = _get(SECTION, "help_text", "")
ANNOUNCE_TEXT = _get(SECTION, "announce_text", "")
ANNOUNCE_MINUTES = _get(SECTION, "announce_minutes", 30, int)
ANNOUNCE_MIN_MESSAGES = _get(SECTION, "announce_min_messages", 10, int)
ANNOUNCE_ONLY_WHEN_LIVE = _get(SECTION, "announce_only_when_live", True, bool)
ANNOUNCE_START_ON = _get(SECTION, "announce_start_on", True, bool)

# Discord !send: who may use it and where the files go (twitch name -> Discord user ID)
DISCORD_TOKEN = _get("discord", "bot_token", "")
DISCORD_ENABLED = bool(DISCORD_TOKEN) and "xxxx" not in DISCORD_TOKEN.lower()
SEND_TARGETS = {}
SEND_WARNINGS = []
if cfg.has_section("send_permissions"):
    for _twitch_name, _discord_id in cfg.items("send_permissions"):
        _twitch_name, _discord_id = _twitch_name.strip().lower(), _discord_id.strip()
        if re.fullmatch(r"\d{15,21}", _discord_id):
            SEND_TARGETS[_twitch_name] = _discord_id
        else:
            SEND_WARNINGS.append(
                f"{_twitch_name}: '{_discord_id}' is not a Discord user ID (it should be a long number), so "
                f"{_twitch_name} can't use !send until it's fixed"
            )

# Catch placeholders and obviously bad values before connecting
for _label, _value in (("token", TOKEN), ("client_id", CLIENT_ID)):
    if "xxxx" in _value.lower():
        _problems.append(f"[twitch] {_label} still has the placeholder value")
if CHECK_FOLLOWERS and (not BROADCASTER_ID or "xxxx" in BROADCASTER_ID.lower()):
    _problems.append("[twitch] broadcaster_id must be filled in when check_followers = true")
if MAX_COUNT < 1:
    _problems.append("[enter_collector] max_count must be at least 1")
if ENTRIES_PER_USER < 1 or SUBSCRIBER_ENTRIES < 1:
    _problems.append("[enter_collector] entries_per_user and subscriber_entries must be at least 1")
if USER_COOLDOWN < 0 or GLOBAL_COOLDOWN < 0 or SEND_COOLDOWN < 0:
    _problems.append("[enter_collector] cooldowns can't be negative")
if MIN_ACCOUNT_AGE_DAYS < 0 or MIN_FOLLOW_HOURS < 0 or MIN_CHAT_MESSAGES < 0:
    _problems.append("[enter_collector] the flag thresholds can't be negative (use 0 to turn one off)")
_have_broadcaster_id = bool(BROADCASTER_ID) and "xxxx" not in BROADCASTER_ID.lower()
if (ENTER_ONLY_WHEN_LIVE or (ANNOUNCE_TEXT and ANNOUNCE_ONLY_WHEN_LIVE)) and not _have_broadcaster_id:
    _problems.append("[twitch] broadcaster_id must be filled in when enter_only_when_live or "
                     "announce_only_when_live is true (the live check needs it)")
if ANNOUNCE_MINUTES < 1 or ANNOUNCE_MIN_MESSAGES < 0:
    _problems.append("[enter_collector] announce_minutes must be at least 1 and announce_min_messages can't be negative")
if len(ANNOUNCE_TEXT.replace("{slots}", str(MAX_COUNT))) > 500:
    _problems.append(f"[enter_collector] announce_text is {len(ANNOUNCE_TEXT)} characters; Twitch allows 500 per message")
if len(ENTER_BLURB) > 300:
    _problems.append(f"[enter_collector] enter_blurb is {len(ENTER_BLURB)} characters; keep it under 300")
if len(HELP_TEXT.replace("{slots}", str(MAX_COUNT))) > 400:
    _problems.append(f"[enter_collector] help_text is {len(HELP_TEXT)} characters; keep it under 400")

if _problems:
    fail(
        f"Please fix these in {SETTINGS_PATH}:\n  - " + "\n  - ".join(_problems)
    )

if not TOKEN.startswith("oauth:"):
    TOKEN = "oauth:" + TOKEN

# The follow date needs a real broadcaster ID (it is optional when check_followers is off)
CAN_LOOKUP_FOLLOWS = bool(BROADCASTER_ID) and "xxxx" not in BROADCASTER_ID.lower()

MOD_COMMANDS = {"!open", "!close", "!reset", "!remove", "!count", "!check", "!send", "!announce",
                "!ignore", "!unignore", "!help"}

DISCORD_API = "https://discord.com/api/v10"
ANNOUNCE_CHECK_SECONDS = 15   # how often the announcement timer looks at the clock and the chat count

CSV_COLUMNS = [
    "timestamp", "event", "username", "entry_number", "account_created", "account_age_days",
    "followed_since", "days_following", "subscriber", "vip", "mod", "account_type",
    "chat_messages_before_entry", "flag_count", "flags", "profile_link",
]


# ---------------------------------------------------------------- files
def load_list(path: Path) -> list:
    """Load lowercase names from a text file, one per line. Duplicates are kept (they are extra entries)."""
    names = []
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                name = line.strip().lower()
                if name:
                    names.append(name)
    return names


def save_list(path: Path, names) -> None:
    """Rewrite a names file from scratch."""
    with open(path, "w", encoding="utf-8") as f:
        for name in names:
            f.write(name + "\n")


def load_state(default_open: bool, default_announce: bool):
    """Return (is_open, announce_on, where_it_came_from).
    The state file has one line per value: is_open=true / announce=false (a missing line uses the settings default)."""
    is_open, announce_on, found = default_open, default_announce, False
    try:
        if state_path.exists():
            for line in state_path.read_text(encoding="utf-8").splitlines():
                key, _, value = line.partition("=")
                on = value.strip().lower() in ("1", "true", "yes", "on", "open")
                if key.strip().lower() == "is_open":
                    is_open, found = on, True
                elif key.strip().lower() == "announce":
                    announce_on, found = on, True
    except OSError as e:
        print(f"Couldn't read {state_path.name}: {e}")
    return is_open, announce_on, (state_path.name if found else "settings.ini (start_open)")


def save_state(is_open: bool, announce_on: bool) -> None:
    """Write the open/closed and announcement state (temp file first so a crash can't leave a half-written file)."""
    try:
        tmp = state_path.with_name(state_path.name + ".tmp")
        tmp.write_text(
            f"is_open={'true' if is_open else 'false'}\nannounce={'true' if announce_on else 'false'}\n",
            encoding="utf-8",
        )
        tmp.replace(state_path)
    except OSError as e:
        print(f"Couldn't save {state_path.name}: {e}")


def clean_name(raw: str) -> str:
    """'@SomeName' -> 'somename'"""
    return raw.strip().lstrip("@").lower()


def is_privileged(author) -> bool:
    """Broadcaster is NOT automatically flagged as a mod by Twitch, so check both."""
    return bool(author.is_mod or author.is_broadcaster)


def is_subscriber(author) -> bool:
    """Subscriber or founder badge."""
    badges = author.badges or {}
    return bool(author.is_subscriber or "subscriber" in badges or "founder" in badges)


# ---------------------------------------------------------------- account analysis (log + !check)
def parse_time(value):
    """Twitch timestamps look like 2025-09-12T03:44:11Z. Returns an aware datetime, or None."""
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def fmt_local(dt) -> str:
    return dt.astimezone().strftime("%Y-%m-%d %H:%M")


def fmt_hours(hours: float) -> str:
    if hours < 1:
        return "under 1 hour"
    if hours < 48:
        return f"{hours:.0f} hour{'s' if round(hours) != 1 else ''}"
    return f"{hours / 24:.0f} days"


def analyze(info, follow, chat_msgs: int, now, entering: bool) -> dict:
    """Turn the raw Twitch data into display fields plus a list of flags.
    info: Twitch user record, {} if not found, None if the lookup failed.
    follow: result of get_follow_info, or None if it wasn't looked up.
    entering: True when describing someone at the moment they entered (changes the wording of flags)."""
    flags = []
    out = {"account_created": "", "account_age_days": "", "account_type": "",
           "followed_since": "", "days_following": ""}

    if info is None:
        flags.append("profile lookup failed (check this account by hand)")
    elif info:
        created = parse_time(info.get("created_at"))
        if created:
            age_days = int((now - created).total_seconds() // 86400)
            out["account_created"] = created.astimezone().strftime("%Y-%m-%d")
            out["account_age_days"] = age_days
            if MIN_ACCOUNT_AGE_DAYS > 0 and age_days < MIN_ACCOUNT_AGE_DAYS:
                flags.append(f"account only {age_days} days old")
        out["account_type"] = info.get("broadcaster_type") or ""
        if FLAG_PROFILE_SIGNALS:
            if "user-default-pictures" in (info.get("profile_image_url") or ""):
                flags.append("default profile picture")
            if not (info.get("description") or "").strip():
                flags.append("empty bio")

    if follow and follow.get("ok"):
        if follow.get("following"):
            fdt = parse_time(follow.get("followed_at"))
            if fdt:
                hours = max(0.0, (now - fdt).total_seconds() / 3600)
                out["followed_since"] = fmt_local(fdt)
                out["days_following"] = round(hours / 24, 1)
                if MIN_FOLLOW_HOURS > 0 and hours < MIN_FOLLOW_HOURS:
                    flags.append(f"followed only {fmt_hours(hours)} {'before entering' if entering else 'ago'}")
        else:
            out["followed_since"] = "not following"

    if MIN_CHAT_MESSAGES > 0 and chat_msgs < MIN_CHAT_MESSAGES:
        where = " before entering" if entering else ""
        if chat_msgs == 0:
            flags.append(f"no chat messages seen{where}")
        else:
            flags.append(f"only {chat_msgs} chat message{'s' if chat_msgs != 1 else ''} seen{where}")

    out["flags"] = flags
    return out


# In-memory state. `entries` is every entry in order; `counts` is entries per user.
entries = load_list(file_path)
counts = Counter(entries)
ignored = dict.fromkeys(load_list(ignore_path))

if entries:
    print(f"Loaded {len(entries)} existing entries ({len(counts)} people) from {file_path.name}")
if ignored:
    print(f"Loaded {len(ignored)} ignored users from {ignore_path.name}")


class Bot(commands.Bot):
    def __init__(self):
        super().__init__(
            token=TOKEN,
            client_id=CLIENT_ID,
            nick=NICK,
            prefix="!",
            initial_channels=[CHANNEL]
        )
        self.is_open, self.announce_on, self._state_source = load_state(START_OPEN, ANNOUNCE_START_ON)
        self._last_user_reply = {}    # (user, key) -> time of last reply
        self._last_global_reply = {}  # key -> time of last reply
        self._pending = set()         # users whose follower check is currently running
        self.chat_counts = Counter()  # normal (non-command) chat messages seen since the bot started
        self.roles_seen = {}          # user -> badges seen on their latest message
        self._unlogged = []           # log rows waiting to be written (e.g. the CSV was open in Excel)
        self._last_send = {}          # twitch user -> time of their last !send
        self.total_chat = 0           # normal viewer chat messages seen since the bot started (for announcements)
        self._announce_anchor = time.monotonic()   # when the announcement clock last started
        self._announce_base = 0       # total_chat at that moment
        self._announce_task = None
        self._live_cache = None       # (is_live, time checked)
        self._live_failed_at = -1e9   # when Twitch last failed to answer the live check
        self._live_lock = None        # created on first use (needs the running event loop)

    # ---------- helpers ----------
    def slots_left(self) -> int:
        return max(0, MAX_COUNT - len(entries))

    def can_reply(self, user: str, key: str, bypass: bool = False) -> bool:
        """Flood protection. Returns True if the bot may answer now, and records that it did."""
        if bypass:
            return True
        now = time.monotonic()
        if now - self._last_global_reply.get(key, -1e9) < GLOBAL_COOLDOWN:
            return False
        if now - self._last_user_reply.get((user, key), -1e9) < USER_COOLDOWN:
            return False
        self._last_global_reply[key] = now
        self._last_user_reply[(user, key)] = now
        return True

    # ---------- events ----------
    async def event_ready(self):
        state = "OPEN" if self.is_open else "CLOSED"
        print(f"Connected as {self.nick} | Watching #{CHANNEL} for !enter")
        print(f"Settings: {SETTINGS_PATH}")
        print(f"Entries will be written to: {file_path}")
        print(f"Entry log (CSV): {log_path}")
        print(f"Max entries: {MAX_COUNT} | Per user: {ENTRIES_PER_USER} | Subscribers: {SUBSCRIBER_ENTRIES}")
        print(f"Entries are {state} (from {self._state_source}) | Follower check: {'ON' if CHECK_FOLLOWERS else 'OFF'}")
        if CAN_LOOKUP_FOLLOWS:
            await self.verify_follower_access()
        else:
            print("No broadcaster_id set: the log's follow date will be blank.")
        await self.verify_discord()

        print(f"Live-only entries: {'ON' if ENTER_ONLY_WHEN_LIVE else 'OFF'}")
        if ENTER_ONLY_WHEN_LIVE or (ANNOUNCE_TEXT and ANNOUNCE_ONLY_WHEN_LIVE):
            live = await self.is_live()
            print("Live check: the channel is currently " +
                  ("LIVE" if live else "offline" if live is False else "unknown (couldn't check)"))
        if ANNOUNCE_TEXT:
            print(f"Announcements: {'ON' if self.announce_on else 'OFF'} (every {ANNOUNCE_MINUTES} min, after at "
                  f"least {ANNOUNCE_MIN_MESSAGES} chat messages{', only while live' if ANNOUNCE_ONLY_WHEN_LIVE else ''})")
            if self._announce_task is None:   # event_ready can fire again after a reconnect
                self._announce_task = asyncio.ensure_future(self.announce_loop())
        else:
            print("Announcements: off (no announce_text set in settings.ini)")
        print("Press Ctrl+C to stop.\n")

    async def event_message(self, message):
        # Ignore messages sent by the bot itself
        if message.echo or message.author is None:
            return

        user = message.author.name.lower()
        display = message.author.name
        mod = is_privileged(message.author)

        # Remember roles and count normal chat (used for the log and !check)
        self.roles_seen[user] = {
            "subscriber": is_subscriber(message.author),
            "vip": bool(message.author.is_vip),
            "mod": bool(message.author.is_mod),
            "broadcaster": bool(message.author.is_broadcaster),
        }

        content = message.content.strip()
        if not content.startswith("!"):
            self.chat_counts[user] += 1
            self.total_chat += 1
            return

        parts = content.split()
        cmd = parts[0].lower()
        args = parts[1:]

        # Ignored users get no response at all (mods/broadcaster can't be locked out)
        if not mod and user in ignored:
            return

        # Mod / broadcaster commands (everyone else's attempts are silently ignored)
        if mod and cmd in MOD_COMMANDS:
            await self.handle_mod_command(message, cmd, args, user)
            return

        # ---------- public commands ----------
        if cmd == "!slots":
            if not self.is_open:
                return
            if self.can_reply(user, "slots", bypass=mod):
                await message.channel.send(
                    f"🤖 @{display} → {len(entries)}/{MAX_COUNT} entries, {self.slots_left()} slots left!"
                )
            return

        if cmd == "!help":
            if not self.is_open:
                return
            if self.can_reply(user, "help", bypass=mod):
                if HELP_TEXT:       # a short help message written for this
                    await message.channel.send(
                        f"🤖 @{display} → " + HELP_TEXT.replace("{slots}", str(self.slots_left()))
                    )
                elif ANNOUNCE_TEXT:   # otherwise the full rules/requirements message
                    await message.channel.send(ANNOUNCE_TEXT.replace("{slots}", str(self.slots_left())))
                else:
                    await message.channel.send(
                        f"🤖 @{display} → Type !enter to join and !slots to see the open spots."
                    )
            return
        if cmd == "!discord":
            if self.can_reply(user, "discord", bypass=mod):
                await message.channel.send(
                    f"🤖 @{display} → Join the CRU Discord: https://discord.gg/SHeMBTQnbz"
                )
            return
        if cmd == "!website":
            if self.can_reply(user, "discord", bypass=mod):
                await message.channel.send(
                    f"🤖 @{display} → Join the CRU gaming website: CRUgaming.com"
                )
            return
        if cmd == "!enter":
            await self.handle_enter(message, user, display)
            return

    # ---------- !enter ----------
    async def blocked(self, message, user: str, display: str, limit: int) -> bool:
        """If this user can't add an entry right now, reply (throttled) and return True.
        This never awaits unless it is blocking, so a passing check can't be interleaved with another entry."""
        if counts[user] >= limit:
            if self.can_reply(user, "dup"):
                text = f"You've already used all {limit} of your entries." if limit > 1 else "You already entered."
                left = self.slots_left()
                if left > 0:
                    text += f" {left} slots left!"
                await message.channel.send(f"🤖 @{display} → {text}")
            print(f"[DUPLICATE] {user} ({counts[user]}/{limit})")
            return True

        if len(entries) >= MAX_COUNT:
            if self.can_reply(user, "full"):
                await message.channel.send(f"🤖 @{display} → Sorry, all slots are full!")
            print(f"[FULL] {user} tried to enter (limit: {MAX_COUNT})")
            return True

        return False

    async def handle_enter(self, message, user: str, display: str):
        author = message.author

        # The broadcaster runs the giveaway and doesn't enter it (add them to the entries file by hand if needed)
        if author.is_broadcaster:
            print(f"[BROADCASTER] {user} typed !enter (broadcaster entries are not accepted)")
            return

        # Entries closed?
        if not self.is_open:
            if self.can_reply(user, "closed"):
                await message.channel.send(f"🤖 @{display} → Entries are currently closed.")
            print(f"[CLOSED] {user} tried to enter")
            return

        # Live-only: entries are accepted only while the stream is live. If Twitch can't tell us (None), let people in.
        if ENTER_ONLY_WHEN_LIVE and await self.is_live() is False:
            if self.can_reply(user, "offline"):
                await message.channel.send(
                    f"🤖 @{display} → Entries are only open while the stream is live. Come back when we're live!"
                )
            print(f"[OFFLINE] {user} tried to enter while the stream is offline")
            return

        # Only subscribers get the extra entry(ies); being a VIP or mod alone isn't enough
        sub = is_subscriber(author)
        limit = SUBSCRIBER_ENTRIES if sub else ENTRIES_PER_USER

        # A follower check for this user is already running: skip the repeat
        if user in self._pending:
            return

        if await self.blocked(message, user, display, limit):
            return

        # Follower check (subscribers, VIPs and mods count as "followers or above", so they skip it)
        follow = None
        if CHECK_FOLLOWERS and not (sub or author.is_mod or author.is_vip):
            self._pending.add(user)
            try:
                follow = await self.get_follow_info(author.id)
            finally:
                self._pending.discard(user)

            if not follow["ok"]:
                if self.can_reply(user, "apierr"):
                    await message.channel.send(
                        f"🤖 @{display} → I couldn't verify your follow status right now. Try again in a moment."
                    )
                return
            if not follow["following"]:
                if self.can_reply(user, "nofollow"):
                    await message.channel.send(
                        f"🤖 @{display} → You’re not following yet. Follow the channel and type !enter again."
                    )
                print(f"[NOT FOLLOWING] {user}")
                return

            # The list may have changed while we waited on the API, so check again
            if await self.blocked(message, user, display, limit):
                return

        # Valid new entry
        entries.append(user)
        counts[user] += 1
        with open(file_path, "a", encoding="utf-8") as f:
            f.write(user + "\n")

        n = counts[user]
        entered_at = datetime.now(timezone.utc)
        chat_msgs = self.chat_counts[user]
        text = "has been entered!" if n == 1 else f"has been entered again (entry #{n})!"
        text += f" {self.slots_left()} slots left!"
        if n < limit:
            text += " As a subscriber you can type !enter once more."
        reply = f"🤖 @{display} → {text}"
        if ENTER_BLURB and len(reply) + 1 + len(ENTER_BLURB) <= 480:
            reply += " " + ENTER_BLURB
        await message.channel.send(reply)
        print(f"[ADDED] {user} entry #{n} (total: {len(entries)}/{MAX_COUNT})")

        # Log the details. This never affects the entry itself, even if something goes wrong here.
        try:
            await self.log_entry(user, author, n, entered_at, chat_msgs, sub, follow)
        except Exception as e:
            print(f"[LOG] Couldn't log {user}: {e}")

    # ---------- entry log ----------
    def write_log(self, rows: list) -> None:
        """Append rows to the CSV. If the file can't be written (e.g. it's open in Excel), keep the rows
        and try again with the next entry."""
        self._unlogged.extend(rows)
        if not self._unlogged:
            return
        try:
            new_file = not log_path.exists() or log_path.stat().st_size == 0
            with open(log_path, "a", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
                if new_file:
                    writer.writeheader()
                writer.writerows(self._unlogged)
            self._unlogged.clear()
        except OSError as e:
            print(f"[LOG] Couldn't write {log_path.name} ({e}). If it's open in another program, close it. "
                  f"{len(self._unlogged)} row(s) will be saved with the next entry.")

    async def log_entry(self, user, author, entry_no, entered_at, chat_msgs, sub, follow):
        info = await self.get_user_info(user_id=author.id)
        if follow is None and CAN_LOOKUP_FOLLOWS:
            follow = await self.get_follow_info(author.id)
        a = analyze(info, follow, chat_msgs, entered_at, entering=True)
        row = {
            "timestamp": entered_at.astimezone().strftime("%Y-%m-%d %H:%M:%S"),
            "event": "entry",
            "username": user,
            "entry_number": entry_no,
            "subscriber": "yes" if sub else "no",
            "vip": "yes" if author.is_vip else "no",
            "mod": "yes" if author.is_mod else "no",
            "chat_messages_before_entry": chat_msgs,
            "flag_count": len(a["flags"]),
            "flags": "; ".join(a["flags"]),
            "profile_link": f"https://www.twitch.tv/{user}",
        }
        for key in ("account_created", "account_age_days", "followed_since", "days_following", "account_type"):
            row[key] = a[key]
        self.write_log([row])
        if a["flags"]:
            print(f"[FLAGGED] {user}: {'; '.join(a['flags'])}")

    # ---------- mod commands ----------
    async def handle_mod_command(self, message, cmd: str, args: list, user: str):
        send = message.channel.send

        if cmd == "!help":
            status = "OPEN" if self.is_open else "CLOSED"
            await send(
                f"🤖 Status: {status} | Commands: !close, !open, !reset, !remove <name>, "
                f"!count, !check <name>, !send log|list, !announce on|off|now, !ignore <name>, !unignore <name> | "
                f"{self.slots_left()} slots open"
            )

        elif cmd == "!close":
            if not self.is_open:
                await send("🤖 Entries are already closed.")
                return
            self.is_open = False
            save_state(self.is_open, self.announce_on)
            await send(f"🤖 Entries are now CLOSED. {len(entries)} entries.")
            print(f"[MOD] {user} closed entries")

        elif cmd == "!open":
            if self.is_open:
                await send("🤖 Entries are already open.")
                return
            self.is_open = True
            save_state(self.is_open, self.announce_on)
            await send(f"🤖 Entries are now OPEN! {self.slots_left()} slots left. Type !enter to join!")
            print(f"[MOD] {user} opened entries")

        elif cmd == "!count":
            status = "OPEN" if self.is_open else "CLOSED"
            await send(
                f"🤖 {len(entries)}/{MAX_COUNT} entries from {len(counts)} people, "
                f"{self.slots_left()} slots left. Entries are {status}."
            )

        elif cmd == "!check":
            await self.handle_check(message, args)

        elif cmd == "!send":
            await self.handle_send(message, args, user)

        elif cmd == "!announce":
            await self.handle_announce(message, args, user)

        elif cmd == "!remove":
            if not args:
                await send("🤖 Usage: !remove <name>")
                return
            name = clean_name(args[0])
            if name not in counts:
                await send(f"🤖 {name} is not on the list.")
                return
            removed = counts.pop(name)
            entries[:] = [e for e in entries if e != name]
            save_list(file_path, entries)
            plural = "entry" if removed == 1 else "entries"
            self.write_log([{
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "event": "removed",
                "username": name,
                "flags": f"removed by {user} ({removed} {plural})",
                "profile_link": f"https://www.twitch.tv/{name}",
            }])
            await send(f"🤖 Removed {removed} {plural} for {name}. {self.slots_left()} slots left.")
            print(f"[MOD] {user} removed {name} ({removed} {plural}; total: {len(entries)}/{MAX_COUNT})")

        elif cmd == "!reset":
            # Safety: require a second word so an accidental !reset can't wipe the list
            if not args or args[0].lower() != "confirm":
                await send(
                    f"🤖 This clears all {len(entries)} entries. Type !reset confirm to proceed "
                    f"(the old list and log are saved as backup files first)."
                )
                return
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            if file_path.exists() and entries:
                backup = file_path.with_name(f"{file_path.stem}_backup_{stamp}{file_path.suffix}")
                file_path.replace(backup)
                print(f"[MOD] Old list saved to {backup.name}")
            self.write_log([])  # flush anything still waiting to be written before the log is moved
            if log_path.exists():
                try:
                    log_backup = log_path.with_name(f"{log_path.stem}_backup_{stamp}{log_path.suffix}")
                    log_path.replace(log_backup)
                    print(f"[MOD] Old log saved to {log_backup.name}")
                except OSError as e:
                    print(f"[LOG] Couldn't move the old log ({e}). Close it if it's open; new rows will be "
                          f"added to the old file until you do.")
            entries.clear()
            counts.clear()
            save_list(file_path, entries)
            await send(f"🤖 Entries cleared. {self.slots_left()} slots open.")
            print(f"[MOD] {user} reset the list")

        elif cmd == "!ignore":
            if not args:
                await send("🤖 Usage: !ignore <name>")
                return
            name = clean_name(args[0])
            if name in (user, NICK):
                await send("🤖 I can't ignore that user.")
                return
            if name in ignored:
                await send(f"🤖 {name} is already ignored.")
                return
            ignored[name] = None
            save_list(ignore_path, ignored)
            note = " (they are still on the entry list; use !remove to take them off)" if name in counts else ""
            await send(f"🤖 Now ignoring {name}.{note}")
            print(f"[MOD] {user} ignored {name}")

        elif cmd == "!unignore":
            if not args:
                await send("🤖 Usage: !unignore <name>")
                return
            name = clean_name(args[0])
            if name not in ignored:
                await send(f"🤖 {name} is not ignored.")
                return
            del ignored[name]
            save_list(ignore_path, ignored)
            await send(f"🤖 No longer ignoring {name}.")
            print(f"[MOD] {user} unignored {name}")

    async def handle_check(self, message, args: list):
        """!check <name>: show one account's age, follow date, chat activity and flags."""
        send = message.channel.send
        if not args:
            await send("🤖 Usage: !check <name>")
            return
        name = clean_name(args[0])
        if not re.fullmatch(r"[a-z0-9_]{1,25}", name):
            await send(f"🤖 '{name}' isn't a valid Twitch username.")
            return

        info = await self.get_user_info(login=name)
        if info is None:
            await send(f"🤖 I couldn't look up {name} right now. Try again in a moment.")
            return
        if not info:
            await send(f"🤖 No Twitch account named {name}.")
            return

        follow = await self.get_follow_info(info["id"]) if CAN_LOOKUP_FOLLOWS else None
        chat_msgs = self.chat_counts.get(name, 0)
        a = analyze(info, follow, chat_msgs, datetime.now(timezone.utc), entering=False)

        if a["account_created"]:
            created = f"created {a['account_created']} ({a['account_age_days']} days old)"
        else:
            created = "creation date unknown"
        if follow is None:
            follow_txt = "follow status not checked"
        elif not follow["ok"]:
            follow_txt = "follow status unknown"
        elif follow["following"]:
            follow_txt = f"following since {a['followed_since']} ({a['days_following']} days)"
        else:
            follow_txt = "NOT following"

        roles = self.roles_seen.get(name)
        if roles is None:
            role_txt = "not seen in chat yet"
        else:
            names = [label for key, label in (("broadcaster", "broadcaster"), ("mod", "mod"),
                                              ("vip", "VIP"), ("subscriber", "subscriber")) if roles[key]]
            role_txt = ", ".join(names) if names else "regular viewer"

        flag_txt = ("Flags: " + "; ".join(a["flags"])) if a["flags"] else "No flags."
        text = (f"🤖 {info.get('display_name') or name}: {created} | {follow_txt} | "
                f"{chat_msgs} chat msgs seen | {counts.get(name, 0)} entries | {role_txt} | {flag_txt}")
        await send(text[:490])

    # ---------- live check ----------
    async def is_live(self):
        """True = the channel is streaming, False = offline, None = couldn't tell.
        The answer is remembered for 60 seconds, so a burst of !enter messages makes one Twitch request, not 100.
        If Twitch can't be reached, the last answer is used for up to 10 minutes."""
        if self._live_lock is None:
            self._live_lock = asyncio.Lock()
        async with self._live_lock:
            now = time.monotonic()
            if self._live_cache and now - self._live_cache[1] < 60:
                return self._live_cache[0]
            # Twitch just failed to answer: don't make every !enter wait on it again for the next 30 seconds
            if now - self._live_failed_at < 30:
                if self._live_cache and now - self._live_cache[1] < 600:
                    return self._live_cache[0]
                return None
            data = await self.api_get("streams", {"user_id": BROADCASTER_ID})
            if data is None:
                self._live_failed_at = time.monotonic()
                if self._live_cache and now - self._live_cache[1] < 600:
                    return self._live_cache[0]
                return None
            live = any(s.get("type") == "live" for s in data.get("data", []))
            self._live_cache = (live, time.monotonic())
            return live

    # ---------- timed announcement ----------
    def reset_announce_clock(self):
        self._announce_anchor = time.monotonic()
        self._announce_base = self.total_chat

    async def post_announcement(self) -> bool:
        channel = self.get_channel(CHANNEL)
        if channel is None:
            print("[ANNOUNCE] Couldn't find the channel to post in.")
            return False
        await channel.send(ANNOUNCE_TEXT.replace("{slots}", str(self.slots_left())))
        print("[ANNOUNCE] posted")
        return True

    async def announce_loop(self):
        """Posts the announcement when BOTH enough time has passed AND enough viewers have chatted since the last one.
        The clock only runs while announcing is possible (on, entries open and not full, and live if required),
        so after the stream starts you get the first announcement a full interval later, not instantly."""
        self.reset_announce_clock()
        while True:
            await asyncio.sleep(ANNOUNCE_CHECK_SECONDS)
            try:
                eligible = self.announce_on and self.is_open and self.slots_left() > 0
                if eligible and ANNOUNCE_ONLY_WHEN_LIVE:
                    eligible = (await self.is_live()) is True
                if not eligible:
                    self.reset_announce_clock()
                    continue
                waited = time.monotonic() - self._announce_anchor
                if waited >= ANNOUNCE_MINUTES * 60 and self.total_chat - self._announce_base >= ANNOUNCE_MIN_MESSAGES:
                    await self.post_announcement()
                    self.reset_announce_clock()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[ANNOUNCE] problem: {e}")

    async def handle_announce(self, message, args: list, user: str):
        """!announce on / off / now (or just !announce for the status)."""
        send = message.channel.send
        what = args[0].lower() if args else ""
        if what == "on":
            self.announce_on = True
            save_state(self.is_open, self.announce_on)
            self.reset_announce_clock()
            note = "" if ANNOUNCE_TEXT else " (but no announce_text is set in settings.ini, so nothing will post)"
            await send(f"🤖 Announcements are ON.{note}")
            print(f"[MOD] {user} turned announcements on")
        elif what == "off":
            self.announce_on = False
            save_state(self.is_open, self.announce_on)
            await send("🤖 Announcements are OFF.")
            print(f"[MOD] {user} turned announcements off")
        elif what == "now":
            if not ANNOUNCE_TEXT:
                await send("🤖 No announce_text is set in settings.ini.")
                return
            if await self.post_announcement():
                self.reset_announce_clock()
            print(f"[MOD] {user} posted the announcement")
        else:
            state = "ON" if self.announce_on else "OFF"
            if not ANNOUNCE_TEXT:
                await send("🤖 Announcements are off: no announce_text is set in settings.ini.")
                return
            live = ", only while live" if ANNOUNCE_ONLY_WHEN_LIVE else ""
            await send(f"🤖 Announcements are {state} (every {ANNOUNCE_MINUTES} min, after at least "
                       f"{ANNOUNCE_MIN_MESSAGES} chat messages{live}). Use !announce on, off or now.")

    # ---------- !send (Discord DM) ----------
    async def handle_send(self, message, args: list, user: str):
        """!send log / !send list: DM the current file to the Discord account set for this person in settings.ini.
        The destination comes ONLY from [send_permissions], never from anything typed in chat."""
        send = message.channel.send
        display = message.author.name
        what = args[0].lower() if args else ""
        if what not in ("log", "list", "entries"):
            await send("🤖 Usage: !send log  or  !send list")
            return
        if not DISCORD_ENABLED:
            await send("🤖 Discord sending isn't set up yet.")
            return
        target = SEND_TARGETS.get(user)
        if not target:
            await send(f"🤖 @{display} → You're not set up to use !send.")
            print(f"[SEND] {user} tried !send but isn't in [send_permissions]")
            return

        wait = SEND_COOLDOWN - (time.monotonic() - self._last_send.get(user, -1e9))
        if wait > 0:
            await send(f"🤖 @{display} → Please wait {int(wait) + 1} more seconds before using !send again.")
            return

        if what == "log":
            path, label = log_path, "log"
            self.write_log([])  # write out any rows still waiting (e.g. the CSV was locked)
        else:
            path, label = file_path, "list"
        try:
            data = path.read_bytes()   # one snapshot, so the file can't change mid-send
        except OSError:
            data = b""
        if not data.strip():
            await send(f"🤖 @{display} → There's no {label} yet.")
            return

        now = datetime.now()
        filename = f"{path.stem}_{now.strftime('%Y%m%d_%H%M%S')}{path.suffix}"
        text = f"Entry {label} as of {now.strftime('%Y-%m-%d %H:%M')}"
        if label == "list":
            text += f" ({len([ln for ln in data.decode('utf-8', 'replace').splitlines() if ln.strip()])} entries)"

        # The cooldown starts only when a send is really attempted (not for "no list yet"), and it is set
        # before the network call so two quick requests can't both go through.
        self._last_send[user] = time.monotonic()
        ok, reason = await self.send_to_discord(target, filename, data, text)
        if ok:
            await send(f"🤖 @{display} → Sent the {label} to your Discord DMs.")
            print(f"[SEND] {user} -> {label} sent to Discord ID {target} ({filename})")
        elif reason == "dm_blocked":
            await send(f"🤖 @{display} → I couldn't DM you. Make sure you're in the Discord server with me and "
                       f"allow DMs from server members.")
        elif reason == "rate_limited":
            await send(f"🤖 @{display} → Discord is busy. Try again in a minute.")
        else:
            await send(f"🤖 @{display} → I couldn't send that right now. Check the console for details.")
        if not ok:
            print(f"[SEND] {user} -> {label} FAILED ({reason}) for Discord ID {target}")

    async def discord_request(self, method: str, path: str, json_body=None, form=None):
        """Call the Discord REST API. Returns (status, parsed_json_or_None); status is None on a network error."""
        headers = {
            "Authorization": f"Bot {DISCORD_TOKEN}",
            "User-Agent": "DiscordBot (https://github.com/digi2600/CRU-Scripts, 1.0)",
        }
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
                async with session.request(method, DISCORD_API + path, headers=headers,
                                           json=json_body, data=form) as resp:
                    try:
                        data = await resp.json(content_type=None)
                    except Exception:
                        data = None
                    return resp.status, data
        except Exception as e:
            print(f"Discord request to {path} failed: {e}")
            return None, None

    async def send_to_discord(self, discord_id: str, filename: str, data: bytes, text: str):
        """Open a DM with the user and attach the file. Returns (ok, reason)."""
        def classify(status, body):
            code = body.get("code") if isinstance(body, dict) else None
            if status == 429:
                return "rate_limited"
            if status == 403 or code == 50007:
                return "dm_blocked"
            if status == 401:
                return "bad_token"
            if status == 404:
                return "unknown_user"
            return f"error {status}" + (f" (code {code})" if code else "")

        status, body = await self.discord_request("POST", "/users/@me/channels", json_body={"recipient_id": discord_id})
        if status != 200 or not isinstance(body, dict) or "id" not in body:
            return False, classify(status, body) if status else "network error"

        form = aiohttp.FormData()
        form.add_field("payload_json", json.dumps({"content": text}), content_type="application/json")
        form.add_field("files[0]", data, filename=filename,
                       content_type="text/csv" if filename.endswith(".csv") else "text/plain")
        status, body = await self.discord_request("POST", f"/channels/{body['id']}/messages", form=form)
        if status in (200, 201):
            return True, ""
        return False, classify(status, body) if status else "network error"

    async def verify_discord(self):
        """Startup self-test: shows who each !send destination resolves to, so a mistyped ID is caught early."""
        if not DISCORD_ENABLED:
            print("Discord: not configured, so !send is turned off.")
            return
        status, body = await self.discord_request("GET", "/users/@me")
        if status == 200:
            print(f"Discord: bot token OK (bot name: {body.get('username')})")
        elif status == 401:
            print("Discord: FAILED (401). The bot token was rejected. Reset it on the Bot page and update settings.ini.")
            return
        else:
            print(f"Discord: couldn't verify the bot token right now (status {status}).")
            return

        status, body = await self.discord_request("GET", "/users/@me/guilds")
        if status == 200:
            servers = ", ".join(g.get("name", "?") for g in body) if body else ""
            print(f"Discord: bot is in: {servers}" if servers else
                  "Discord: the bot isn't in any server yet. Open its Install Link and add it to your server.")

        if not SEND_TARGETS:
            print("Discord: no valid entries in [send_permissions], so nobody can use !send yet.")
        for twitch_name, discord_id in SEND_TARGETS.items():
            status, body = await self.discord_request("GET", f"/users/{discord_id}")
            if status == 200:
                shown = body.get("username") or "?"
                if body.get("global_name"):
                    shown += f" (display name: {body['global_name']})"
                print(f"  !send for {twitch_name} -> Discord user {shown}")
            elif status == 404:
                print(f"  !send for {twitch_name}: NO Discord user has the ID {discord_id}. Check that ID!")
            else:
                print(f"  !send for {twitch_name}: couldn't look up ID {discord_id} (status {status})")
        for warning in SEND_WARNINGS:
            print(f"  WARNING: {warning}")

    # ---------- Twitch API ----------
    def _api_headers(self) -> dict:
        return {
            "Client-ID": CLIENT_ID,
            "Authorization": f"Bearer {TOKEN.replace('oauth:', '')}"
        }

    async def api_get(self, endpoint: str, params: dict):
        """GET from the Twitch Helix API. Returns the parsed JSON, or None if anything went wrong."""
        url = f"https://api.twitch.tv/helix/{endpoint}"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
                async with session.get(url, headers=self._api_headers(), params=params) as resp:
                    if resp.status == 200:
                        return await resp.json()
                    text = await resp.text()
                    print(f"API Error {resp.status} on {endpoint}: {text}")
                    return None
        except Exception as e:
            print(f"API request to {endpoint} failed: {e}")
            return None

    async def get_user_info(self, user_id=None, login=None):
        """Twitch profile: created_at, broadcaster_type, description, profile_image_url...
        Returns the record, {} if no such user, or None if the lookup failed."""
        params = {"id": user_id} if user_id else {"login": login}
        data = await self.api_get("users", params)
        if data is None:
            return None
        users = data.get("data", [])
        return users[0] if users else {}

    async def get_follow_info(self, user_id) -> dict:
        """Does this user follow the channel? ok=False means we couldn't tell (API/network error)."""
        data = await self.api_get("channels/followers", {"broadcaster_id": BROADCASTER_ID, "user_id": user_id})
        if data is None:
            return {"ok": False, "following": False, "followed_at": None}
        rows = data.get("data", [])
        if rows:
            return {"ok": True, "following": True, "followed_at": rows[0].get("followed_at")}
        return {"ok": True, "following": False, "followed_at": None}

    async def verify_follower_access(self):
        """Startup self-test so a bad token/permission shows up here instead of as confusing chat replies."""
        url = "https://api.twitch.tv/helix/channels/followers"
        params = {"broadcaster_id": BROADCASTER_ID, "first": 1}
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
                async with session.get(url, headers=self._api_headers(), params=params) as resp:
                    if resp.status == 200:
                        print("Follower lookup: OK (token can read this channel's followers)")
                    elif resp.status == 401:
                        print("Follower lookup: FAILED (401). The token was rejected: it may be expired, "
                              "belong to a different Client ID, or be missing the moderator:read:followers scope.")
                    elif resp.status == 403:
                        print("Follower lookup: FAILED (403). The account that owns the token must be the "
                              "broadcaster or a moderator of the channel.")
                    else:
                        print(f"Follower lookup: FAILED ({resp.status}): {await resp.text()}")
        except Exception as e:
            print(f"Follower lookup self-test failed: {e}")

    async def event_command_error(self, ctx, error):
        # Silently ignore "command not found" errors
        if isinstance(error, commands.CommandNotFound):
            return
        print(f"Command error: {error}")


if __name__ == "__main__":
    bot = Bot()
    bot.run()