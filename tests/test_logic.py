"""Dates, matching, merging, change detection, commute estimates and site output."""
from datetime import datetime, timedelta

import pytest

from tracker import commute, events, merge, site, util
from tracker.http import looks_like_challenge
from tracker.models import CLOSED, COMING_SOON, OPEN, Scheme


# ---------------------------------------------------------------- dates and names
@pytest.mark.parametrize("text,expected", [
    ("Applications Close: 23 December 2026 at 14:00", "2026-12-23T14:00"),
    ("open until 5pm Wednesday 9th of December 2026", "2026-12-09T17:00"),
    ("The closing date is 5.00 pm Wednesday 9th of December 2026", "2026-12-09T17:00"),
    ("until 12 noon on Monday, 2 November 2026", "2026-11-02T12:00"),
    ("reopen at 9am on Wednesday 21 October 2026", "2026-10-21T09:00"),
    ("Listed: 16/12/2026", "2026-12-16T12:00"),
    ("06 Jan. 2027", "2027-01-06T12:00"),
])
def test_parse_datetime_text(text, expected):
    assert util.iso(util.parse_datetime_text(text)).startswith(expected)


def test_dublin_timezone_handles_summer_time():
    assert util.iso(util.parse_datetime_text("10 June 2026 at 12:00")).endswith("+01:00")
    assert util.iso(util.parse_datetime_text("10 December 2026 at 12:00")).endswith("+00:00")


@pytest.mark.parametrize("a,b,same", [
    ("Oscar Traynor Woods – Phase Two", "Oscar Traynor Woods, Coolock Lane, Coolock, Dublin 17", True),
    ("Harman's Rest", "Harman’s Rest, Turvey Avenue, Donabate", True),
    ("DeVerdon Place", "De Verdon Place", True),
    ("Parkside (Nov26)", "Parkside, Belmayne, Dublin 13", True),
    ("Semple Woods", "Stoneview, Walkinstown", False),
    ("The Grange", "The Grange Phase 2", True),
])
def test_names_match(a, b, same):
    assert util.names_match(a, b) is same


def test_county_of():
    assert util.county_of("Donabate, Co. Dublin") == "Dublin"
    assert util.county_of("Dublin 17") == "Dublin"
    assert util.county_of("Mullingar, Co. Westmeath") == "Westmeath"
    assert util.county_of("Fontenoy Place, Bray Head") == "Wicklow"
    assert util.county_of("Somewhere unknown") is None


def test_challenge_detection():
    assert looks_like_challenge(403, "<title>Just a moment...</title>")
    assert looks_like_challenge(200, "<title>One moment, please...</title> Please wait while your request is being verified")
    # A captcha script on a normal page is not a challenge
    assert not looks_like_challenge(200, '<script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script><h1>News</h1>')


# ---------------------------------------------------------------- merge
def S(**kw):
    base = dict(id="portal:x", source="portal", name="X", url="https://e/x", status=CLOSED)
    base.update(kw)
    return Scheme(**base)


def test_provider_listing_folds_into_portal_record():
    p = S(id="portal:otw", name="Oscar Traynor Woods, Coolock Lane", provider_key="cluid", listed="2026-11-24")
    c = S(id="cluid:otw2", source="cluid", name="Oscar Traynor Woods – Phase Two", provider_key="cluid",
          url="https://cluid/otw2", apply_url="https://keyholder/otw")
    out = merge.merge([p], [c], {})
    assert len(out) == 1
    assert out[0].also_on == [{"source": "cluid", "url": "https://cluid/otw2"}]
    assert out[0].apply_url == "https://keyholder/otw"
    assert out[0].aliases == ["cluid:otw2"]


def test_live_provider_listing_without_portal_record_is_kept_as_early():
    old_portal = S(id="portal:barn", name="Barnwell Point Apartments", provider_key="lda", listed="2024-01-10")
    lda = S(id="lda:barnwell-11", source="lda", name="Barnwell Point, Hansfield, Dublin 15",
            provider_key="lda", status=OPEN)
    out = {s.id: s for s in merge.merge([old_portal], [lda], {})}
    assert "lda:barnwell-11" in out and out["lda:barnwell-11"].status == OPEN
    assert "portal" in out["lda:barnwell-11"].notes[0] or out["lda:barnwell-11"].notes


def test_closed_provider_history_is_dropped():
    out = merge.merge([], [S(id="cluid:old", source="cluid", name="Old place", provider_key="cluid")], {})
    assert out == []


def test_past_closing_date_closes_scheme():
    past = util.iso(util.now() - timedelta(hours=2))
    out = merge.merge([S(status=OPEN, closes=past)], [], {})
    assert out[0].status == CLOSED


def test_coming_soon_becomes_open_when_opening_time_passes():
    out = merge.merge([S(status=COMING_SOON, opens=util.iso(util.now() - timedelta(minutes=5)),
                         closes=util.iso(util.now() + timedelta(days=5)))], [], {})
    assert out[0].status == OPEN


# ---------------------------------------------------------------- events
def D(**kw):
    extra = {k: kw.pop(k) for k in ("issue", "reminded") if k in kw}
    d = S(**kw).to_dict()
    d.update(extra)
    return d


def test_events_new_open_and_first_run_filter():
    cur = [D(id="portal:a", status=OPEN), D(id="portal:b", status=CLOSED)]
    ev = events.detect(cur, {}, first_run=True)
    assert [(e.kind, e.scheme["id"]) for e in ev] == [("opened", "portal:a")]


def test_events_status_transitions_and_vanished():
    prev = {"portal:a": D(id="portal:a", status=COMING_SOON, issue=5),
            "portal:b": D(id="portal:b", status=OPEN, issue=6),
            "portal:c": D(id="portal:c", status=OPEN, issue=7)}
    cur = [D(id="portal:a", status=OPEN), D(id="portal:b", status=CLOSED)]
    kinds = {(e.kind, e.scheme["id"]) for e in events.detect(cur, prev, first_run=False)}
    assert ("opened", "portal:a") in kinds
    assert ("closed", "portal:b") in kinds
    assert ("closed", "portal:c") in kinds  # vanished
    assert cur[0]["issue"] == 5  # issue number carried over


def test_vanished_ignored_when_source_failed():
    prev = {"cluid:x": D(id="cluid:x", source="cluid", status=OPEN, issue=9)}
    assert events.detect([], prev, first_run=False, failed_sources={"cluid"}) == []


def test_closing_soon_reminder_once():
    soon = util.iso(util.now() + timedelta(hours=10))
    prev = {"portal:a": D(id="portal:a", status=OPEN, closes=soon, issue=3)}
    cur = [D(id="portal:a", status=OPEN, closes=soon)]
    ev = events.detect(cur, prev, first_run=False)
    assert [e.kind for e in ev] == ["closing_soon"]
    cur2 = [D(id="portal:a", status=OPEN, closes=soon)]
    prev2 = {"portal:a": dict(prev["portal:a"], reminded=True)}
    assert events.detect(cur2, prev2, first_run=False) == []


def test_early_entry_absorbed_by_portal_is_not_a_new_alert():
    prev = {"lda:new-1": D(id="lda:new-1", source="lda", status=OPEN, issue=12)}
    cur = [D(id="portal:new", status=OPEN, aliases=["lda:new-1"])]
    ev = events.detect(cur, prev, first_run=False)
    assert [e.kind for e in ev] == ["now_on_portal"]
    assert cur[0]["issue"] == 12


# ---------------------------------------------------------------- commute
def test_commute_estimates_are_plausible():
    # Semple Woods, Donabate (portal map point)
    c = commute.estimate(53.48138, -6.15350)
    assert c["station"] == "Donabate" and 45 <= c["minutes"] <= 65
    # Montpelier, Dublin 7, next to Luas Red Line
    c = commute.estimate(53.3497, -6.2930)
    assert c["via"] in ("luas", "walk") and c["minutes"] <= 30
    # Clongriffin DART area
    c = commute.estimate(53.4035, -6.1505)
    assert c["station"] == "Clongriffin" and c["minutes"] <= 40
    # Mullingar: no Dublin rail stop within reach
    assert commute.estimate(53.5265, -7.3381)["minutes"] is None
    # No map point: station named in the address
    c = commute.estimate(None, None, "Harman's Rest, Turvey Avenue, Donabate")
    assert c["station"] == "Donabate" and c["approx_location"]


# ---------------------------------------------------------------- site files
def test_calendar_is_valid_ics():
    s = D(id="portal:semp", name="Semple Woods, Donabate, Co. Dublin", status=OPEN,
          closes=util.iso(util.now() + timedelta(days=3)), rent_from=1612.31, provider="Tuath Housing")
    ics = site.calendar([s], "https://example.org/")
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == 1 and "TRIGGER:-P1D" in ics
    assert all(len(l.encode()) <= 75 for l in ics.split("\r\n"))
    assert "SUMMARY:Applications close: Semple Woods\\, Donabate\\, Co. Dublin" in ics.replace("\r\n ", "")


def test_site_build(tmp_path):
    payload = {"generated": util.iso(util.now()), "repo": "u/r",
               "config": {"site_url": "https://example.org/", "commute_max": 45, "alert_counties": ["Dublin"]},
               "schemes": [D(id="portal:a", name="A </script><b>", status=OPEN)],
               "pipeline": [], "news": [], "status": {}}
    site.build(tmp_path, payload)
    html = (tmp_path / "index.html").read_text()
    assert "/*__DATA__*/null" not in html
    assert "</script><b>" not in html.split("const DATA =", 1)[1].split("\n", 1)[0]
    for f in ("data.json", "calendar.ics", "feed.xml", ".nojekyll"):
        assert (tmp_path / f).exists()


def test_news_alerts_only_for_your_area():
    from tracker.run import news_in_area
    cfg = {"alert_counties": ["Dublin", "Kildare", "Meath", "Wicklow"]}
    assert news_in_area("Applications open for cost rental two-bed apartments for €1,400 in Hansfield", cfg)
    assert news_in_area("LDA to deliver 412 'cost rental' homes at Swords development", cfg)
    assert news_in_area("Over 400 below-market rental apartments set to be delivered in Dublin", cfg)
    assert not news_in_area("Applications open for cost rental homes at Bishopstown housing estate", cfg)
    assert not news_in_area("Gallery: Look inside Cork's newest cost-rental homes as applications open", cfg)
