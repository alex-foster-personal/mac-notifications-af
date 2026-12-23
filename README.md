# mac-notifications-af

A small command line tool that prints the records in the macOS Notification Center database as a table, newest first. It is for Mac users who want to look back through, search or script against their own notifications from a terminal.

Started Fri 6 Feb 2026 as a private tool. This public copy was cleaned up and published, with a fresh history, on Wed 23 Dec 2026.

![One command lists made-up Mac notifications in a table, newest first, with the app, the title and the full message.](docs/demo.svg)

## Requirements

- macOS. The tool looks for the database location used by macOS 15 (Sequoia) and later, then for the older location.
- Python 3.11 or newer. The `python3` that ships with Apple's developer tools may be older, so check `python3 --version`.
- The [rich](https://github.com/Textualize/rich) package.
- Permission to read the database. macOS protects it, so your terminal app will usually need Full Disk Access (System Settings > Privacy & Security > Full Disk Access). Restart the terminal after changing it. Every program you run in that terminal gets the same access.

## Install

```sh
git clone https://github.com/alex-foster-personal/mac-notifications-af.git
cd mac-notifications-af
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

If you have [uv](https://docs.astral.sh/uv/), you can skip the last two lines and use `uv run mac_notifications.py` wherever this page says `.venv/bin/python mac_notifications.py`.

## Use

```sh
.venv/bin/python mac_notifications.py          # every record
.venv/bin/python mac_notifications.py 20       # the 20 newest
.venv/bin/python mac_notifications.py 20 --db /path/to/db   # a copy of a database
```

Output for two made-up records in an 80 column terminal:

```text
                         macOS Notifications
┏━━━┳━━━━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━┓
┃ # ┃ Time         ┃ App       ┃ Title            ┃ Body             ┃
┡━━━╇━━━━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━┩
│ 1 │ Dec 16 07:46 │ Messages  │ Example Person   │ Lunch on Friday? │
├───┼──────────────┼───────────┼──────────────────┼──────────────────┤
│ 2 │ Dec 16 05:00 │ Reminders │ Water the plants │ Today            │
└───┴──────────────┴───────────┴──────────────────┴──────────────────┘

Total: 2 notifications
DB: demo.db
```

A terminal at least 120 columns wide also shows:

- **Opens**: a guess at what clicking the notification opens, such as a link stored in the record or `open -b <bundle id>`. The tool only prints it, it never opens anything. Links come from the sender, so check one before opening it, and do not paste it unquoted into a shell.
- **Acts**: the titles of the notification's action buttons.
- **UID**: a short ID made from the app, title and delivery time.

To search, import the module from your own script in this folder. You can also pipe the table through another program, but piped output is 80 columns wide unless you set `COLUMNS`, and long text wraps onto several lines.

```python
from mac_notifications import get_notifications

for n in get_notifications(limit=50):
    if "invite" in n.title.lower():
        print(n.delivered_date, n.app_name, n.title)
```

In these results `delivered_date` is in UTC; call `.astimezone()` on it for local time. Each result also has `style_label` (`banner`, `alert` or `none`), which the table does not show.

To read a copy of the database, copy `db` together with `db-wal` and `db-shm` if they are there, because the newest records may still be in the `-wal` file. A copy holds your notification text, so keep it private and delete it when you are done.

## How it works

Notification Center keeps a SQLite database. The tool opens it read-only, joins the `record` table to the `app` table, and decodes the binary property list stored with each record into app, title, subtitle, body, identifier and action titles. A notification whose identifier holds the web address of one of a few common sites, as web notifications delivered through a browser do, is labelled with the site's name. Control characters are removed from notification text before it is printed. Nothing is sent over the network.

## Test

```sh
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

The tests build their own small database from made-up records. They do not read your notifications and they also run on Linux.

## Uninstall

The tool installs nothing outside its folder, so delete the folder. If you gave your terminal Full Disk Access only for this, turn it off again. Downloaded packages also stay in the cache of pip or `uv`, whichever you used, and `uv` keeps any Python it had to download.

## Known gaps

- The database is private to Apple and undocumented. A macOS update can change or move it.
- The tests use a database made to the layout the tool expects. They do not prove that it matches the database on your macOS version.
- Only records still in the database are shown. It is not a permanent history.
- The meaning of the style numbers (1 banner, 2 alert), the Messages `sms://` link and the Opens column in general are inferences and may be wrong.
- Times are shown in your local time zone without the year.
- There is no built-in search, filtering or machine-readable output.
- Terminals narrower than 120 columns leave out the Opens, Acts and UID columns, and very narrow ones wrap or squeeze the rest.

## Licence

Apache-2.0, see [LICENSE](LICENSE). Copyright 2026 Alex Foster.
