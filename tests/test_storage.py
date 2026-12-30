"""SQLite storage: saving, campaigns, history, safety lists and the one-time JSON import."""
import json
import os

import pandas as pd
import pytest

from conftest import lead


def frame(*rows):
    return pd.DataFrame(list(rows))


def test_new_database_starts_empty(store):
    df = store.load_campaign()
    assert list(df.columns) == store.COLUMNS and len(df) == 0
    assert store.list_archives() == [] and store.sent_today_count() == 0


def test_save_and_load_keeps_order_types_and_unicode(store):
    rows = [lead(3, need_score=60, company="Café Ñandú Roofing"), lead(1, need_score=""), lead(2, need_score=25)]
    store.save_campaign(frame(*rows))
    df = store.load_campaign()
    assert list(df["id"]) == [3, 1, 2]                       # app order kept
    assert list(df["need_score"]) == [60, "", 25]            # ints stay ints, blanks stay blank
    assert df.loc[0, "company"] == "Café Ñandú Roofing"


def test_save_replaces_the_whole_campaign(store):
    store.save_campaign(frame(lead(1), lead(2), lead(3)))
    store.save_campaign(frame(lead(2)))
    assert list(store.load_campaign()["id"]) == [2]


def test_real_and_test_campaigns_are_separate(store):
    store.save_campaign(frame(lead(1)), test=False)
    store.save_campaign(frame(lead(7), lead(8)), test=True)
    assert len(store.load_campaign(test=False)) == 1
    assert len(store.load_campaign(test=True)) == 2


def test_failed_save_changes_nothing(store):
    """A save is one transaction: if any row is bad, the old data must survive untouched."""
    store.save_campaign(frame(lead(1), lead(2)))
    with pytest.raises(Exception):
        store.save_campaign(frame(lead(5), lead(6, notes={"not", "storable"})))  # a set can't be stored
    assert list(store.load_campaign()["id"]) == [1, 2]


def test_archive_and_reopen_campaign(store):
    assert store.archive_campaign("Empty") is None           # nothing to archive
    store.save_campaign(frame(lead(1, status="sent"), lead(2, status="drafted")))
    name = store.archive_campaign("Campaign 1")
    assert name.endswith("Campaign-1")
    assert len(store.load_campaign()) == 0                    # fresh, empty campaign
    assert store.list_archives() == [name]
    s = store.archive_summaries()[0]
    assert (s["leads"], s["sent"], s["drafted"]) == (2, 1, 1)
    assert store.load_sent_history() == {"owner1@example.com"}  # only the sent lead
    assert os.path.exists(os.path.join(store.ARCHIVE_DIR, name + ".xlsx"))

    store.save_campaign(frame(lead(9)))                       # work in progress...
    store.open_archive(name)                                  # ...is auto-archived, never lost
    assert list(store.load_campaign()["id"]) == [1, 2]
    assert len(store.list_archives()) == 1
    assert list(store._archive_rows(store.list_archives()[0])["id"]) == [9]


def test_archive_names_never_collide(store):
    store.save_campaign(frame(lead(1)))
    a = store.archive_campaign("Same")
    store.save_campaign(frame(lead(2)))
    b = store.archive_campaign("Same")
    assert a != b and len(store.list_archives()) == 2


def test_test_mode_sends_never_enter_the_real_history(store):
    store.log_send("Real@Example.com", "Real Co", test=False, subject="Hi")
    store.log_send("practice@example.com", "Test Co", test=True)
    assert store.sent_today_count(test=False) == 1 and store.sent_today_count(test=True) == 1
    assert store.load_sent_history() == {"real@example.com"}


def test_daily_limit_counts_across_campaigns(store):
    store.save_campaign(frame(lead(1)))
    store.log_send("a@example.com")
    store.archive_campaign("Old")                             # starting a new campaign...
    store.log_send("b@example.com")
    assert store.sent_today_count() == 2                      # ...does not reset the daily count


def test_do_not_contact_list(store):
    store.add_dnc(["Stop@Example.com", "stop@example.com ", ""])
    assert store.load_dnc() == {"stop@example.com"}
    store.save_dnc(["new@example.com", "  "])
    assert store.load_dnc() == {"new@example.com"}


def test_profile_and_ui_settings(store):
    p = store.load_profile()
    assert p["company_name"] == "Acme Agency" and p["bcc"] == ""
    store.save_profile({**p, "bcc": "partner@example.com"})
    assert store.load_profile()["bcc"] == "partner@example.com"
    store.save_ui({"test_mode": True})
    store.save_ui({"dashboard": False})
    assert store.load_ui() == {"test_mode": True, "dashboard": False}


def test_all_sent_lists_each_address_once(store):
    store.log_send("x@example.com", "X Co", subject="First")
    store.save_campaign(frame(lead(1, email="X@example.com", status="sent", sent_at="2026-01-01T10:00:00")))
    store.archive_campaign("Old")
    df = store.all_sent()
    assert list(df["Email"].str.lower()) == ["x@example.com"]
    assert df.loc[0, "Subject"] == "First"                    # the most detailed record wins


def test_old_json_files_are_imported_once(store):
    d = store.DATA_DIR
    os.makedirs(os.path.join(d, "archive"))
    with open(os.path.join(d, "campaign.json"), "w", encoding="utf-8") as f:
        json.dump([lead(1), lead(2)], f)
    with open(os.path.join(d, "test_campaign.json"), "w", encoding="utf-8") as f:
        json.dump([lead(5)], f)
    with open(os.path.join(d, "archive", "2026-01-02_0900_Old-Campaign.json"), "w", encoding="utf-8") as f:
        json.dump([lead(3, status="sent")], f)
    with open(os.path.join(d, "send_log.jsonl"), "w", encoding="utf-8") as f:
        f.write(json.dumps({"at": "2026-01-02T09:30:00", "email": "owner3@example.com", "test": False}) + "\n")
        f.write("not json\n")                                 # a damaged line is skipped, not fatal
    with open(os.path.join(d, "do_not_contact.txt"), "w", encoding="utf-8") as f:
        f.write("NoThanks@example.com\n")
    with open(os.path.join(d, "company_profile.json"), "w", encoding="utf-8") as f:
        json.dump({"company_name": "Acme Agency"}, f)

    assert list(store.load_campaign()["id"]) == [1, 2]
    assert list(store.load_campaign(test=True)["id"]) == [5]
    assert store.list_archives() == ["2026-01-02_0900_Old-Campaign"]
    assert store.load_dnc() == {"nothanks@example.com"}
    assert store.load_profile()["company_name"] == "Acme Agency"
    assert len(store.all_sent()) == 1

    store._ready_for = None                                   # a restart must not import twice
    assert len(store.load_campaign()) == 2 and len(store.list_archives()) == 1
