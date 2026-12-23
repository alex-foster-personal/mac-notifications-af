"""Tests run against a small database built here from made-up records.

Nothing reads the real Notification Center, so they also run on Linux.
"""
import io
import plistlib
import sqlite3
from datetime import datetime, timezone

import pytest
from rich.console import Console

import mac_notifications as mn

CHAT = "com.example.chat"
BROWSER = "com.example.browser"
MESSAGES = "com.apple.MobileSMS"


def blob(bundle, **req):
    return plistlib.dumps({"app": bundle, "req": req}, fmt=plistlib.FMT_BINARY)


def build_db(path, records):
    """records: (bundle id, data blob, delivered timestamp, style)."""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE app (app_id INTEGER PRIMARY KEY, identifier TEXT)")
    conn.execute(
        "CREATE TABLE record (app_id INTEGER, data BLOB, delivered_date REAL, style INTEGER)"
    )
    for app_id, (bundle, data, delivered, style) in enumerate(records, 1):
        conn.execute("INSERT INTO app VALUES (?, ?)", (app_id, bundle))
        conn.execute("INSERT INTO record VALUES (?, ?, ?, ?)", (app_id, data, delivered, style))
    conn.commit()
    conn.close()
    return path


def one(tmp_path, bundle, style=1, delivered=100.0, **req):
    db = build_db(tmp_path / "db", [(bundle, blob(bundle, **req), delivered, style)])
    [notification] = mn.get_notifications(db_path=db)
    return notification


def render(notifications, width=200):
    out = io.StringIO()
    mn.render_table(notifications, "db", Console(file=out, width=width))
    return out.getvalue()


@pytest.fixture
def sample_db(tmp_path):
    return build_db(tmp_path / "db", [
        (CHAT, blob(CHAT, titl="Oldest"), 100.0, 1),
        (CHAT, blob(CHAT, titl="Newest"), 300.0, 2),
        (CHAT, blob(CHAT, titl="Middle"), 200.0, 0),
    ])


def test_newest_first(sample_db):
    titles = [n.title for n in mn.get_notifications(db_path=sample_db)]
    assert titles == ["Newest", "Middle", "Oldest"]


def test_limit(sample_db):
    titles = [n.title for n in mn.get_notifications(limit=2, db_path=sample_db)]
    assert titles == ["Newest", "Middle"]


def test_styles(sample_db):
    newest, middle, oldest = mn.get_notifications(db_path=sample_db)
    assert newest.style_label == "alert"
    assert middle.style_label == "none"
    assert oldest.style_label == "banner"


def test_fields(tmp_path):
    n = one(
        tmp_path, CHAT, delivered=86400.0,
        titl="Example Person", subt="Project room", body="Lunch on Friday?",
        iden="abc-123", scat={"acts": [{"ti": "Reply"}, {"ti": "Mute"}]},
    )
    assert (n.app, n.app_name) == (CHAT, "Chat")
    assert (n.title, n.subtitle, n.body) == ("Example Person", "Project room", "Lunch on Friday?")
    assert n.delivered_date == datetime(2001, 1, 2, tzinfo=timezone.utc)
    assert n.identifier == "abc-123"
    assert n.actions == ["Reply", "Mute"]
    assert len(n.uid) == 8


def test_category_that_is_not_a_dictionary(tmp_path):
    assert one(tmp_path, CHAT, titl="Hi", scat="plain-category").actions == []


def test_web_push_is_named_after_the_site(tmp_path):
    n = one(tmp_path, BROWSER, iden="p#https://web.whatsapp.com/#tag")
    assert n.app_name == "WhatsApp (web)"
    assert n.deeplink == "https://web.whatsapp.com/"


def test_lookalike_host_is_not_renamed(tmp_path):
    n = one(tmp_path, BROWSER, iden="p#https://notdiscord.com#tag")
    assert n.app_name == "Browser"


def test_explicit_link_wins(tmp_path):
    n = one(tmp_path, CHAT, durl="example://open/1", iden="p#https://example.com#t")
    assert n.deeplink == "example://open/1"


@pytest.mark.parametrize("durl", ["echo oops", "example://a b", "example://a\nb", "no-scheme"])
def test_stored_link_that_is_not_a_link_is_ignored(tmp_path, durl):
    assert one(tmp_path, CHAT, durl=durl).deeplink == f"open -b {CHAT}"


def test_thread_link_is_only_for_messages(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert one(tmp_path / "a", MESSAGES, thre="person@example.com").deeplink == "sms://person@example.com"
    assert one(tmp_path / "b", CHAT, thre="room-7").deeplink == f"open -b {CHAT}"


def test_open_command_is_quoted_for_the_shell(tmp_path):
    n = one(tmp_path, "com.example.chat; echo oops")
    assert n.deeplink == "open -b 'com.example.chat; echo oops'"


def test_control_characters_are_dropped(tmp_path):
    data = plistlib.dumps(
        {"app": CHAT, "req": {"titl": "a\x1b]0;x\x07b", "body": "one\ntwo\r"}},
        fmt=plistlib.FMT_BINARY,
    )
    db = build_db(tmp_path / "db", [(CHAT, data, 1.0, 1)])
    [n] = mn.get_notifications(db_path=db)
    assert n.title == "a]0;xb"
    assert n.body == "one\ntwo"


def test_square_brackets_are_printed_as_written(tmp_path):
    n = one(tmp_path, CHAT, titl="[/nope]", subt="[bold]", body="[red]hi")
    output = render([n])
    for text in ("[/nope]", "[bold]", "[red]hi"):
        assert text in output
    assert "Total: 1 notifications" in output


def test_narrow_terminal_leaves_out_columns(tmp_path):
    n = one(tmp_path, CHAT, titl="Example Person", body="Lunch on Friday?")
    narrow = render([n], width=80)
    assert "Opens" not in narrow and n.uid not in narrow
    assert "Lunch" in narrow
    assert max(len(line) for line in narrow.splitlines()) <= 80
    wide = render([n], width=120)
    assert "Opens" in wide and n.uid in wide


def test_undecodable_records_are_counted(tmp_path):
    db = build_db(tmp_path / "db", [
        (CHAT, b"not a plist", 2.0, 1),
        (CHAT, None, 3.0, 1),
        (CHAT, blob(CHAT, titl="Fine"), 1.0, 1),
    ])
    notifications, skipped = mn.read_database(db)
    assert [n.title for n in notifications] == ["Fine"]
    assert skipped == 2


def test_database_is_opened_read_only(sample_db, monkeypatch):
    connect = sqlite3.connect
    refused = []

    def connect_and_try_to_write(*args, **kwargs):
        conn = connect(*args, **kwargs)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("DELETE FROM record")
        refused.append(True)
        return conn

    monkeypatch.setattr(mn.sqlite3, "connect", connect_and_try_to_write)
    assert len(mn.get_notifications(db_path=sample_db)) == 3
    assert refused == [True]


def test_path_characters_are_not_read_as_uri_options(sample_db):
    odd = sample_db.rename(sample_db.with_name("copy?mode=rw#1 %41"))
    assert len(mn.get_notifications(db_path=odd)) == 3


def test_cli_prints_a_table(sample_db, capsys):
    assert mn.main(["--db", str(sample_db), "1"]) == 0
    assert "Total: 1 notifications" in capsys.readouterr().out


def test_cli_accepts_a_count_too_big_for_sqlite(sample_db, capsys):
    assert mn.main(["--db", str(sample_db), str(2**64)]) == 0
    assert "Total: 3 notifications" in capsys.readouterr().out


def test_cli_missing_file(tmp_path, capsys):
    missing = tmp_path / "absent"
    assert mn.main(["--db", str(missing)]) == 1
    assert "no such database file" in capsys.readouterr().err
    assert not missing.exists()


def test_cli_wrong_kind_of_file(tmp_path, capsys):
    wrong = tmp_path / "notes.txt"
    wrong.write_text("plain text, not a database\n" * 20)
    assert mn.main(["--db", str(wrong)]) == 1
    assert "cannot read the notification database" in capsys.readouterr().err


def test_cli_rejects_negative_count():
    with pytest.raises(SystemExit) as stop:
        mn.main(["-1"])
    assert stop.value.code == 2


def test_no_database_on_this_machine(tmp_path, monkeypatch):
    monkeypatch.setattr(mn, "DB_CURRENT", tmp_path / "absent")
    monkeypatch.setattr(mn, "_darwin_user_dir", lambda: None)
    with pytest.raises(FileNotFoundError):
        mn.get_db_path()


def test_older_location(tmp_path, monkeypatch):
    legacy = tmp_path / "com.apple.notificationcenter/db2/db"
    legacy.parent.mkdir(parents=True)
    legacy.touch()
    monkeypatch.setattr(mn, "DB_CURRENT", tmp_path / "absent")
    monkeypatch.setattr(mn, "_darwin_user_dir", lambda: tmp_path)
    assert mn.get_db_path() == legacy


def test_reads_rows_still_in_the_write_ahead_log(sample_db):
    writer = sqlite3.connect(sample_db)
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute(
            "INSERT INTO record VALUES (1, ?, 400.0, 1)", (blob(CHAT, titl="Just in"),)
        )
        writer.commit()
        assert mn.get_notifications(limit=1, db_path=sample_db)[0].title == "Just in"
    finally:
        writer.close()
