# CRU-Scripts

Small Twitch chat tools for the **#untouchablecru** channel. Every script reads the same `settings.ini`, so your Twitch token and IDs only live in one place.

Currently included:

| Script | What it does |
| --- | --- |
| `enter_collector.py` | Collects `!enter` entries from chat into a text file (for a giveaway / wheel spin), with slot limits, follower checks, subscriber bonus entries, mod controls, and a review log that flags suspicious accounts. |

---

## enter_collector.py

Viewers type `!enter` in chat. The bot adds their name to a text file, tells them how many slots are left, and stops when the list is full. Mods control it from chat.

### Requirements

- Python 3
- `pip install twitchio==2.10.0`
- A Twitch account for the bot (it must be a **moderator** of the channel if you use the follower check)

### Setup

1. Copy `settings.example.ini` to `settings.ini` (same folder as the script, or one folder above it).
2. Fill in the `[twitch]` section:
   - **Token and Client ID:** get both from [twitchtokengenerator.com](https://twitchtokengenerator.com). Log in as the bot account and request these scopes: `chat:read`, `chat:edit`, `moderator:read:followers`.
   - **Broadcaster ID:** the channel's numeric ID. Look it up with [this converter](https://www.streamweasels.com/tools/convert-twitch-username-to-user-id/). Only needed when `check_followers = true`.
   - **Nick:** the bot account's name (lowercase). It must match the account that owns the token.
3. Run it: `python enter_collector.py`

If `settings.ini` is missing, the script creates a template and exits. If a value is missing, still a placeholder, or invalid, it lists every problem and exits instead of connecting. When the follower check is on, the startup output also reports whether the token can read the channel's followers (and tells you what to fix if it can't).

> **Keep `settings.ini` private.** It contains your token and is listed in `.gitignore`. Only `settings.example.ini` (placeholders) belongs in the repo. If a token is ever posted publicly, regenerate it.

### Settings

`[twitch]` is shared by every script that reads `settings.ini`. `[enter_collector]` is specific to this script. Changes apply the next time the script starts.

| Setting | Default | Meaning |
| --- | --- | --- |
| `output_file` | `enter_collector_entries.txt` | The entry list, one line per entry |
| `ignore_file` | `enter_collector_ignored.txt` | Users the bot ignores (managed with `!ignore` / `!unignore`) |
| `state_file` | `enter_collector_state.txt` | Remembers whether entries were open or closed |
| `log_file` | `enter_collector_log.csv` | Review log with details about every entry (see below) |
| `check_followers` | `true` | Only followers, subscribers, VIPs and mods can enter |
| `max_count` | `100` | Maximum **total** entries (hard cap) |
| `entries_per_user` | `1` | Entries per normal user |
| `subscriber_entries` | `2` | Entries per subscriber |
| `start_open` | `true` | Open/closed state to use before the state file exists |
| `user_cooldown` | `30` | Seconds before the bot answers the same user again for the same command |
| `global_cooldown` | `5` | Seconds between any two bot answers of the same kind |
| `send_cooldown` | `60` | Seconds a person must wait between `!send` requests |
| `enter_only_when_live` | `true` | `!enter` only works while the stream is live (needs `broadcaster_id`) |
| `enter_blurb` | empty | Short reminder added to the end of every successful `!enter` reply |
| `help_text` | empty | What viewers get when they type `!help` (falls back to `announce_text`) |
| `announce_text` | empty | The timed chat announcement (empty = no announcements). `{slots}` shows open slots |
| `announce_minutes` | `30` | Minimum minutes between announcements |
| `announce_min_messages` | `10` | Viewer chat messages needed since the last announcement |
| `announce_only_when_live` | `true` | Only announce while the stream is live |
| `announce_start_on` | `true` | Whether announcements are on before a mod has used `!announce on/off` |
| `min_account_age_days` | `30` | Flag accounts younger than this (0 = off) |
| `min_follow_hours` | `24` | Flag people who followed less than this many hours before entering (0 = off) |
| `min_chat_messages` | `1` | Flag people with fewer normal chat messages than this (0 = off) |
| `flag_profile_signals` | `true` | Also flag a default profile picture or an empty bio |

File names are relative to the script's folder (absolute paths also work).

`settings.ini` also has two sections for the Discord feature: `[discord]` (the bot token) and `[send_permissions]` (who may use `!send`, see below).

### Who can enter

- **Followers, subscribers, VIPs and mods** can enter. A VIP or subscriber who doesn't follow is fine.
- **Everyone else** is asked to follow first.
- **Subscribers** (including founders) get a second entry, entered by typing `!enter` again. Being only a VIP or only a mod doesn't count. A mod who is also subscribed gets two.
- **The broadcaster** can't enter. The bot ignores their `!enter` (add their name to the file by hand if you really want it there).
- **Ignored users** get no response at all.

Each entry uses one slot, so a subscriber's second entry counts toward `max_count`. The entry file never goes past `max_count` lines, and a subscriber's name appears on two lines (two spots on the wheel).

### Entry log and suspicious-account flags

For a large giveaway you want to weed out throwaway accounts made just to enter. The bot keeps two separate files:

- **The entries file** has only usernames, one per line. It's the clean list you copy into Discord and the wheel page.
- **The log (`enter_collector_log.csv`)** has one row per entry for you to review. Open it in Excel or Google Sheets and sort by `flag_count`.

Each row records the time of entry, username, entry number, account creation date and age in days, the date they followed this channel and for how long, whether they're a subscriber/VIP/mod, account type (affiliate/partner), how many normal chat messages they sent before entering, a list of flags, and a link to their Twitch profile. Removals (`!remove`) are also logged as a `removed` row.

**Flags only mark entries. They never block anyone.** Everyone who qualifies is still entered. You review the flagged rows, click through to the profile when something looks off (that's where you can see their own follower count, whether they've ever streamed, and so on), and use `!remove <name>` on the ones that look fake. That frees the slot for a real viewer while entries are open, and the entries file is then your final list.

The flags are:

- account younger than `min_account_age_days`
- followed less than `min_follow_hours` before entering
- fewer than `min_chat_messages` normal chat messages while the bot was running
- default profile picture / empty bio (if `flag_profile_signals` is on)
- profile lookup failed (the entry still counts; check that account by hand)

Things to know:

- **Twitch doesn't let a bot see how many followers a viewer has** unless that viewer's own channel authorized the app, so that number isn't in the log. The profile link column is there so you can look at the few flagged accounts yourself.
- **Chat activity is only counted while the script is running** (it isn't saved between restarts). Start the bot well before the giveaway so regulars build up a count.
- The follow date needs `broadcaster_id` in `settings.ini` and the bot account to be a moderator. Without them, that column stays blank.
- If the CSV is open in Excel and can't be written to, the entry still counts and the rows are saved the next time the file is available. Close the file or use a copy.
- `!reset confirm` also moves the log to a timestamped backup, so each giveaway starts with a fresh log.

### Live-only entries and giveaway announcements

**Live-only entries.** With `enter_only_when_live = true`, `!enter` only works while the stream is live. Offline, viewers are told entries open when you're live. Mod commands always work. The bot asks Twitch whether the channel is live and remembers the answer for a minute, so a burst of `!enter` messages doesn't hammer Twitch. If Twitch can't be reached, the bot uses its last answer for up to 10 minutes, and after that lets entries through rather than blocking everyone.

**Giveaway messages.** Three optional texts in `settings.ini` (one line each, `{slots}` is replaced with the open slot count):

- `announce_text`: the full message, posted to chat on a timer.
- `enter_blurb`: a short reminder added to the end of each successful `!enter` reply.
- `help_text`: what viewers get from `!help` while entries are open.

**How the timer decides when to post.** The announcement goes out only when **both** are true: at least `announce_minutes` have passed **and** at least `announce_min_messages` normal viewer chat messages have come in since the last one. Commands and the bot's own messages don't count, so a quiet or dead chat is never spammed. It only runs while entries are open, not full, and (by default) the stream is live. When any of those stops being true, the clock and message count restart, so after a stream starts the first announcement comes a full interval later and only once viewers are chatting. The timer also starts fresh each time the bot starts.

Mods can control it from chat with `!announce on`, `!announce off`, `!announce now` (post immediately) or `!announce` (show the status). The on/off choice is remembered between runs.

### Sending the list or log to Discord (`!send`)

A broadcaster or mod can type `!send list` or `!send log` in chat and the bot sends the current file as an **attachment in a Discord DM**. They click the file to download it. Each request sends a fresh copy with a timestamp in the file name, so older copies stay in the DM history.

Security rules:

- **The destination comes only from `settings.ini`.** The `[send_permissions]` section maps a Twitch name to a Discord user ID. Nothing typed in chat can change where a file goes, so a typo or a rogue mod can't redirect it.
- **Only listed people can use it.** Mods who aren't listed get "You're not set up to use !send". Non-mods are ignored.
- **Only two files can be sent** (the entries list and the log), never any other file.
- **A cooldown** (`send_cooldown`) stops repeated requests from flooding someone's DMs.

Setup:

1. Create an application at [discord.com/developers/applications](https://discord.com/developers/applications). On the **Bot** page click **Reset Token** and copy it into `bot_token` under `[discord]`. Keep it private. No privileged intents are needed.
2. On the **Installation** page add the `bot` scope under Guild Install, open the Install Link and add the bot to your Discord server (this needs the Manage Server permission).
3. For each person, turn on Developer Mode in Discord (User Settings, Advanced), right-click them and choose **Copy User ID**. This is a long number, not their Discord username. Add a line under `[send_permissions]`:

```ini
[send_permissions]
some_twitch_name = 123456789012345678
```

Each person must be in the same server as the bot and allow DMs from server members, or Discord will refuse the message (the bot tells them in chat).

When the script starts, it prints which Discord account each ID belongs to (for example `!send for untouchablecru -> Discord user cru4life`) and warns about any ID that doesn't exist or isn't a number, so a typo shows up before you need it.

### Commands

**Everyone**

| Command | What it does |
| --- | --- |
| `!enter` | Add yourself to the list |
| `!slots` | Show entries used and slots left |
| `!help` | Short instructions from `help_text` (only answers while entries are open) |

**Mods and the broadcaster**

| Command | What it does |
| --- | --- |
| `!open` / `!close` | Open or close entries (saved, so it survives a restart) |
| `!count` | Entries, number of people, slots left, and open/closed status |
| `!check <name>` | Look up one account: age, follow date, chat messages seen, entries, role, and any flags |
| `!send log` / `!send list` | DM the current log or entries list to your Discord account (only for people in `[send_permissions]`) |
| `!announce on` / `off` / `now` | Turn the timed announcement on or off, or post it right now. `!announce` alone shows the status |
| `!remove <name>` | Remove all of that person's entries |
| `!reset` | Shows a warning. Use `!reset confirm` to clear the list; the old list and log are saved first as `<file>_backup_<timestamp>` copies |
| `!ignore <name>` / `!unignore <name>` | Block or unblock a user (they stay on the list until you `!remove` them) |
| `!help` | Status, the command list, and open slots |

Mod commands typed by anyone else are silently ignored.

### Flood protection

The bot answers the same user at most once per `user_cooldown` seconds per command, and any command at most once per `global_cooldown` seconds overall. Mods are exempt. This only limits the bot's **replies**: every valid new entry is always recorded, even when many people type `!enter` at the same moment. Throttled replies are dropped, not queued.

### Keeping it running on Windows (watchdog)

`run_enter_collector.bat` starts the bot and restarts it a few seconds after it stops or crashes. Each stop is written to `watchdog.log` with the time and exit code. If the bot stops because of a problem in `settings.ini` (exit code 2), the watchdog doesn't loop. It shows the message and waits so you can fix the file.

To start it automatically with Windows Task Scheduler (**Create Task**, not Basic Task; menu wording may vary slightly by Windows version):

1. **General:** give it a name. "Run only when user is logged on" lets you see the console window.
2. **Triggers:** add one, **At log on** (or **At startup** if the PC runs without anyone logged in).
3. **Actions:** **Start a program**, browse to `run_enter_collector.bat`, and set **Start in** to the folder that holds the script and `settings.ini`.
4. **Settings:** set "If the task is already running, do not start a new instance". Also **untick "Stop the task if it runs longer than 3 days"**, which is on by default and would stop the bot after 3 days.

What it does and doesn't cover:

- It restarts the bot when it **exits**. The Twitch library already reconnects on its own if Twitch drops the connection, so a restart is only needed when the whole program stops.
- Entries, the open/closed state, the ignore list and whether announcements are on are all saved on disk and survive a restart. Chat activity counts (used for the "no chat" flag) and the announcement timer start over.
- Run **only one copy** of the bot (or watchdog) at a time, or it will answer twice in chat.
- Add `watchdog.log` to `.gitignore`.

### Files it creates

| File | Purpose |
| --- | --- |
| `settings.ini` | Your settings (private, not committed) |
| entries file | The list of entries. Open it to copy names into your wheel |
| ignored file | Ignored users |
| state file | Open/closed status and whether announcements are on |
| log file | The review log (CSV) described above |
| watchdog.log | log file showing any run time errors.

These runtime files, and the timestamped backups made by `!reset`, should be listed in `.gitignore`. A pattern like `enter_collector_*` covers all of them as long as the file names start that way. If any were committed before being ignored, run `git rm --cached <file>` once to stop tracking them.

### Notes

- Restarting the script keeps the existing entries and the open/closed state.
- If the Twitch API can't be reached during a follower check, the viewer is asked to try again instead of being told they aren't following.
- Race conditions are handled: repeat `!enter` messages while a follower check is running are skipped, and the list is re-checked after the check finishes so the cap can't be exceeded.

---

## Possible future additions

Not implemented yet: a `!draw` command, a fuller Discord bridge, and a general channel bot, all reading the same `settings.ini`.

## License

MIT. See `LICENSE`.
