import sqlite3
from datetime import datetime, timezone

from radar import db, digest


def _con(tmp_path):
    return db.connect(tmp_path / "t.db")


def test_send_once_per_et_day_across_dst(tmp_path):
    con = _con(tmp_path)
    # EDT starts Sunday March 14, 2027. 08:40 UTC is 3:40 EST on Mar 13 and 4:40 EDT on Mar 14.
    ok, day = digest.should_send(con, datetime(2027, 3, 13, 8, 40, tzinfo=timezone.utc))
    assert ok and day == "2027-03-13"
    digest.mark_sent(con, day, 3)
    assert not digest.should_send(con, datetime(2027, 3, 13, 10, 20, tzinfo=timezone.utc))[0]
    ok, day = digest.should_send(con, datetime(2027, 3, 14, 8, 40, tzinfo=timezone.utc))
    assert ok and day == "2027-03-14"


def test_too_early(tmp_path):
    con = _con(tmp_path)
    # 07:00 UTC in winter = 2:00 EST: too early, the 08:40 run will send.
    assert not digest.should_send(con, datetime(2027, 1, 5, 7, 0, tzinfo=timezone.utc))[0]


def test_sample_does_not_block_daily(tmp_path):
    con = _con(tmp_path)
    digest.mark_sent(con, "2027-01-05", 0, kind="sample")
    assert digest.should_send(con, datetime(2027, 1, 5, 9, 10, tzinfo=timezone.utc))[0]
