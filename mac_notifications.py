#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["rich>=13.0.0"]
# ///
# Copyright 2026 Alex Foster
# SPDX-License-Identifier: Apache-2.0
"""mac-notifications-af: list macOS Notification Center records in a terminal.

Opens the Notification Center SQLite database read-only, decodes the binary
property list stored with each record, and prints a table, newest first.
"""
from __future__ import annotations

import argparse
import hashlib
import plistlib
import re
import shlex
import sqlite3
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

# Core Data timestamps count seconds from this moment.
_CD_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)

# Database location on macOS 15 (Sequoia) and later.
DB_CURRENT = Path.home() / "Library/Group Containers/group.com.apple.usernoted/db2/db"
# Older releases keep it under the per-user Darwin directory.
_DB_LEGACY_SUFFIX = "com.apple.notificationcenter/db2/db"

_MESSAGES_BUNDLE = "com.apple.mobilesms"

# Narrower terminals leave out the Opens, Acts and UID columns.
WIDE_TERMINAL = 120

# Keys are lower-case bundle identifiers.
_APP_NAMES: dict[str, str] = {
    _MESSAGES_BUNDLE: "Messages",
    "com.apple.mail": "Mail",
    "com.apple.ical": "Calendar",
    "com.apple.reminders": "Reminders",
    "com.apple.findmy": "Find My",
    "com.apple.facetime": "FaceTime",
    "com.apple.appstore": "App Store",
    "com.tinyspeck.slackmacgap": "Slack",
    "com.electron.dockerdesktop": "Docker Desktop",
}

# Sites whose web push notifications arrive under a browser's bundle identifier.
_WEB_PUSH_NAMES: dict[str, str] = {
    "app.slack.com": "Slack (web)",
    "web.whatsapp.com": "WhatsApp (web)",
    "mail.google.com": "Gmail (web)",
    "calendar.google.com": "GCal (web)",
    "teams.microsoft.com": "Teams (web)",
    "discord.com": "Discord (web)",
}

STYLE_NONE = 0
STYLE_BANNER = 1
STYLE_ALERT = 2
_STYLE_LABELS = {STYLE_NONE: "none", STYLE_BANNER: "banner", STYLE_ALERT: "alert"}

# C0 and C1 control characters, keeping tab and newline.
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")

# A scheme, a colon, and no white space.
_LINK = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:\S+")

_ACCESS_HINT = (
    "On macOS, give your terminal app Full Disk Access in System Settings > "
    "Privacy & Security, then restart the terminal."
)


@dataclass
class Notification:
    """One decoded notification record."""

    app: str
    app_name: str
    title: str
    subtitle: str
    body: str
    delivered_date: datetime
    identifier: str
    uid: str = ""
    deeplink: str = ""
    style: int = 0
    actions: list[str] = field(default_factory=list)

    @property
    def style_label(self) -> str:
        return _STYLE_LABELS.get(self.style, f"?{self.style}")


def _text(value: object) -> str:
    """Turn a plist value into a string that is safe to print in a terminal.

    Senders choose notification text, so control characters (including the
    escape that starts a terminal sequence) are dropped.
    """
    return _CONTROL_CHARS.sub("", str(value))


def _make_uid(app: str, title: str, delivered_ts: float) -> str:
    """Short deterministic ID from app, title and timestamp."""
    raw = f"{app}:{title}:{delivered_ts}"
    return hashlib.sha256(raw.encode()).hexdigest()[:8]


def _darwin_user_dir() -> Optional[Path]:
    try:
        result = subprocess.run(
            ["getconf", "DARWIN_USER_DIR"], capture_output=True, text=True
        )
    except FileNotFoundError:
        return None
    out = result.stdout.strip()
    return Path(out) if result.returncode == 0 and out else None


def get_db_path() -> Path:
    """Locate the notification database for the current user.

    Raises FileNotFoundError if there is none, and PermissionError if macOS
    does not let this process look at it.
    """
    try:
        DB_CURRENT.stat()
        return DB_CURRENT
    except FileNotFoundError:
        pass
    user_dir = _darwin_user_dir()
    if user_dir and (user_dir / _DB_LEGACY_SUFFIX).is_file():
        return user_dir / _DB_LEGACY_SUFFIX
    raise FileNotFoundError("macOS notification database not found")


def _friendly_name(bundle_id: str) -> str:
    return _APP_NAMES.get(bundle_id.lower(), bundle_id.split(".")[-1].title())


def _url_in(identifier: str) -> str:
    """Return the web URL embedded in a request identifier, or ''.

    Web push identifiers look like 'p#https://example.com/#tag', where '#'
    separates the parts.
    """
    match = re.search(r"https?://[^#\s]+", identifier)
    return match.group(0) if match else ""


def _app_name(identifier: str, bundle_id: str) -> str:
    """Name the web app behind a web push, otherwise the delivering app."""
    url = _url_in(identifier)
    if url:
        try:
            host = urlsplit(url).hostname
        except ValueError:
            host = None
        if host in _WEB_PUSH_NAMES:
            return _WEB_PUSH_NAMES[host]
    return _friendly_name(bundle_id)


def _extract_deeplink(req: dict, bundle_id: str) -> str:
    """Best guess at what clicking the notification opens. Never executed."""
    # The sender chooses "durl". Only a link is shown, so that free text cannot
    # pass for one of the commands this column also holds.
    if _LINK.fullmatch(durl := _text(req.get("durl", ""))):
        return durl
    if url := _url_in(_text(req.get("iden", ""))):
        return url
    if bundle_id.lower() == _MESSAGES_BUNDLE and (thread := req.get("thre")):
        return f"sms://{_text(thread)}"
    # Quoted because someone may paste this into a shell.
    return f"open -b {shlex.quote(bundle_id)}"


def _parse_record(row: tuple) -> Optional[Notification]:
    """Parse one database row, or return None if it cannot be decoded."""
    bundle_from_table, data_blob, delivered_ts, style = row
    try:
        record = plistlib.loads(data_blob, fmt=plistlib.FMT_BINARY)
        req = record.get("req", {})
        bundle_id = _text(record.get("app", bundle_from_table or "unknown"))
        title = _text(req.get("titl", ""))
        identifier = _text(req.get("iden", ""))

        category = req.get("scat")
        acts = category.get("acts", []) if isinstance(category, dict) else []
        actions = [
            _text(act["ti"]) for act in acts if isinstance(act, dict) and act.get("ti")
        ]

        delivered = delivered_ts or 0
        return Notification(
            app=bundle_id,
            app_name=_app_name(identifier, bundle_id),
            title=title,
            subtitle=_text(req.get("subt", "")),
            body=_text(req.get("body", "")),
            delivered_date=_CD_EPOCH + timedelta(seconds=delivered),
            identifier=identifier,
            uid=_make_uid(bundle_id, title, delivered),
            deeplink=_extract_deeplink(req, bundle_id),
            style=style or 0,
            actions=actions,
        )
    except Exception:
        # The format is private to Apple; one odd record must not hide the rest.
        return None


def read_database(db_path: Path, limit: int = 0) -> tuple[list[Notification], int]:
    """Return (notifications newest first, count of undecodable records).

    limit=0 means every record.
    """
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        query = """
            SELECT a.identifier, r.data, r.delivered_date, r.style
            FROM record r
            LEFT JOIN app a ON r.app_id = a.app_id
            ORDER BY r.delivered_date DESC
        """
        if limit > 0:
            rows = conn.execute(query + " LIMIT ?", (limit,)).fetchall()
        else:
            rows = conn.execute(query).fetchall()
    finally:
        conn.close()

    parsed = [_parse_record(row) for row in rows]
    notifications = [n for n in parsed if n is not None]
    return notifications, len(parsed) - len(notifications)


def get_notifications(limit: int = 0, db_path: Optional[Path] = None) -> list[Notification]:
    """Read and parse notifications, newest first. limit=0 means all."""
    return read_database(db_path or get_db_path(), limit)[0]


def render_table(notifications: list[Notification], db_path: Path, console=None) -> None:
    """Print notifications as a table.

    Cells are rich Text objects so that square brackets in a notification are
    printed as written instead of being read as rich markup.
    """
    from rich.console import Console
    from rich.table import Table
    from rich.text import Text

    console = console or Console()
    wide = console.width >= WIDE_TERMINAL
    table = Table(title="macOS Notifications", show_lines=True, title_style="bold cyan")
    table.add_column("#", style="dim", justify="right")
    table.add_column("Time", style="dim")
    table.add_column("App", style="bold green", overflow="fold")
    table.add_column("Title", style="bold white", max_width=24, overflow="fold")
    table.add_column("Body", style="white", max_width=32, overflow="fold")
    if wide:
        table.add_column("Opens", style="cyan", max_width=30, overflow="fold")
        table.add_column("Acts", style="dim yellow", max_width=14, overflow="fold")
        table.add_column("UID", style="dim magenta", min_width=8)

    for index, n in enumerate(notifications, 1):
        title = Text(n.title)
        if n.subtitle:
            title.append(f"\n{n.subtitle}", style="dim")
        row = [
            str(index),
            n.delivered_date.astimezone().strftime("%b %d %H:%M"),
            Text(n.app_name),
            title,
            Text(n.body),
        ]
        if wide:
            row += [Text(n.deeplink), Text(" | ".join(n.actions)), n.uid]
        table.add_row(*row)

    console.print(table)
    console.print(Text(f"\nTotal: {len(notifications)} notifications", style="dim"))
    console.print(Text(f"DB: {db_path}", style="dim"), soft_wrap=True)


def _count(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return min(number, sys.maxsize)  # the largest SQLite accepts


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="List macOS Notification Center records, newest first."
    )
    parser.add_argument(
        "count", nargs="?", type=_count, default=0,
        help="how many records to show (default 0, meaning all)",
    )
    parser.add_argument(
        "--db", type=Path,
        help="read this database file instead of the current user's",
    )
    args = parser.parse_args(argv)

    try:
        db_path = args.db or get_db_path()
        if args.db and not db_path.is_file():
            print(f"error: no such database file: {db_path}", file=sys.stderr)
            return 1
        notifications, skipped = read_database(db_path, args.count)
    except (OSError, sqlite3.Error) as error:
        print(f"error: cannot read the notification database: {error}", file=sys.stderr)
        print(_ACCESS_HINT, file=sys.stderr)
        return 1

    render_table(notifications, db_path)
    if skipped:
        print(f"warning: skipped {skipped} records that could not be decoded", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
