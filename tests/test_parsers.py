"""Parsers against real pages saved on 20 Dec 2026. If a provider changes its layout,
re-save the page into tests/fixtures and these tests show what broke."""
from pathlib import Path

import pytest

from tracker.models import CLOSED, OPEN, UNKNOWN
from tracker.sources import news, portal, providers

FX = Path(__file__).parent / "fixtures"


def read(name):
    return (FX / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------- portal
def test_portal_list_page_one():
    items = portal.parse_list(read("portal_list_p1.html"))
    assert len(items) == 12
    semp = items[0]
    assert semp.id == "portal:semp"
    assert semp.name == "Semple Woods, Donabate, Co. Dublin"
    assert semp.status == OPEN
    assert semp.rent_from == 1612
    assert semp.county == "Dublin"
    assert semp.listed == "2026-12-16"
    assert semp.ber == "A2"
    assert items[1].name.startswith("Greville Park") and items[1].county == "Westmeath"
    assert {i.status for i in items[2:]} == {CLOSED}
    assert portal.total_count(read("portal_list_p1.html")) == 231
    assert portal.has_next(read("portal_list_p1.html"))


def test_portal_list_older_page_has_known_schemes():
    names = [s.name for s in portal.parse_list(read("portal_list_p3.html"))]
    assert any("Woodbrook" in n for n in names)
    assert any("Harman" in n for n in names)
    assert any("Griffin Point" in n for n in names)


def test_portal_coming_soon_skips_purchase_and_reads_opening_banner():
    # The saved page only has purchase schemes, which must be ignored.
    assert portal.parse_list(read("portal_coming_soon.html"), portal.SOON_URL) == []
    html = read("portal_coming_soon.html").replace("/buy/ballycomyn2/", "/rent/ballycomyn2/").replace(
        "Properties to Buy</p>", "Properties to Rent</p>", 1)
    items = portal.parse_list(html, portal.SOON_URL)
    assert items[0].id == "portal:ballycomyn2"
    assert items[0].status == "coming_soon"
    assert items[0].opens.startswith("2027-01-06")


def test_portal_calendar_events():
    cal = portal.parse_calendar(read("portal_calendar.html"))
    assert cal["semp"]["deadline"] == "2026-12-23"
    assert cal["semp"]["opened"] == "2026-12-16"
    assert cal["greville"]["deadline"] == "2026-12-22"
    assert cal["ballynak"]["closed"] == "2026-12-18"
    assert cal["ballynak"]["opened"] == "2026-12-11"
    assert len(cal) > 100


def test_portal_detail_open_scheme():
    d = portal.parse_detail(read("portal_detail_semp.html"))
    assert d["closes"] == "2026-12-23T14:00+00:00"
    assert d["apply_url"] == "https://tuathhousing.ie/cost-rental/"
    assert d["provider"] == "Tuath Housing"
    assert d["units"] == 1
    assert d["bedrooms"] == "2 Bed"
    assert d["rents"] == [{"type": "two bedroom apartment", "homes": 1, "rent": 1612.31}]
    assert d["lat"] == pytest.approx(53.4814, abs=1e-3)
    assert d["lon"] == pytest.approx(-6.1535, abs=1e-3)


def test_portal_detail_closed_scheme_with_wide_table():
    d = portal.parse_detail(read("portal_detail_harmen.html"))
    assert d["provider"] == "Oaklee"
    assert d.get("status_hint") == CLOSED
    rents = {r["rent"] for r in d["rents"]}
    assert {1509, 1705, 1800} <= rents
    assert all(r["homes"] for r in d["rents"])


# ---------------------------------------------------------------- Clúid
def test_cluid_list():
    items = providers.parse_cluid_list(read("cluid_list.html"))
    assert len(items) >= 30
    otw = items[0]
    assert otw.id == "cluid:oscar-traynor-woods-phase-two"
    assert otw.location == "Coolock Lane, Coolock, Dublin 17"
    assert otw.status == UNKNOWN  # "Applications close" label: decided from the detail page
    assert all(i.provider_key == "cluid" for i in items)
    assert sum(i.status == CLOSED for i in items) >= 30


def test_cluid_detail_closed_with_date_and_table():
    d = providers.parse_cluid_detail(read("cluid_detail_otw2.html"))
    assert d["closes"] == "2026-12-09T17:00+00:00"
    assert d["closed_banner"] is True
    assert d["rents"] == [{"type": "One-bedroom", "homes": 10, "rent": 1245.0}]


# ---------------------------------------------------------------- Respond
def test_respond_posts():
    import json
    posts = json.loads(read("respond_closed.json"))
    items = providers.parse_respond_posts(posts, CLOSED)
    assert len(items) == 19
    assert items[0].name == "Waterfall Heights, Cork" and items[0].county == "Cork"
    assert any(i.id == "respond:rathborne-wharf" for i in items)


def test_respond_categories_present():
    import json
    cats = {c["slug"]: c for c in json.loads(read("respond_categories.json"))}
    assert {"current-listings", "coming-soon", "closed-cost-rental"} <= set(cats)


# ---------------------------------------------------------------- Circle
def test_circle():
    items = providers.parse_circle(read("circle_list.html"))
    assert [i.name for i in items] == [
        "Lanestown View, Donabate", "The Mills, Castletroy, Limerick", "Fontenoy Place, Bray Head, Co Wicklow"]
    assert {i.status for i in items} == {CLOSED}
    assert items[0].county == "Dublin" and items[2].county == "Wicklow"


# ---------------------------------------------------------------- Oaklee
def test_oaklee_news_list_and_articles():
    posts = providers.parse_oaklee_news(read("oaklee_news.html"))
    titles = [p["title"] for p in posts]
    assert any("Harman" in t for t in titles)
    hits = [p for p in posts if providers._OAKLEE_TITLE.search(p["title"]) and " at " in p["title"]]
    assert len(hits) >= 2

    d = providers.parse_oaklee_article(read("oaklee_article_harman.html"),
                                       "Applications open for 68 Cost Rental homes at Harman’s Rest, Donabate")
    assert d["name"] == "Harman’s Rest"
    assert d["location"] == "Donabate"
    assert d["closes"].isoformat().startswith("2026-11-02T12:00")
    assert {r["rent"] for r in d["rents"]} >= {1509, 1705, 1800}

    d = providers.parse_oaklee_article(read("oaklee_article_sidings.html"),
                                       "Applications reopen for one-bedroom Cost Rental apartments at The Sidings, Adamstown")
    assert d["opens"].isoformat().startswith("2026-10-21T09:00")
    assert d["closes"].isoformat().startswith("2026-11-02T12:00")
    assert d["rent_from"] == 1525


# ---------------------------------------------------------------- LDA
def test_lda_cards():
    items = providers.parse_lda_list(read("lda_list.html"))
    assert len(items) >= 40
    b = items[0]
    assert b.id == "lda:barnwell-point-hansfield-dublin-15-10"
    assert b.name == "Barnwell Point, Hansfield, Dublin 15"
    assert b.status == CLOSED and b.rent_from == 1400 and b.county == "Dublin"


def test_lda_detail_registration_deadline():
    html = "<main><p>Please note registrations close at 12 noon on Wednesday 10th of June 2026.</p>" \
           "<p>Two-bedroom apartment - From €1,450 per calendar month</p><a href='https://apply.example/x'>Apply Here</a></main>"
    d = providers.parse_lda_detail(html)
    assert d["closes"] == "2026-06-10T12:00+01:00"
    assert d["apply_url"] == "https://apply.example/x"
    assert d["rents"][0]["rent"] == 1450


# ---------------------------------------------------------------- news
def test_news_feed():
    items = news.parse_feed(read("news.xml"))
    assert len(items) >= 5
    assert all(i["title"] and i["url"].startswith("http") for i in items)
    assert len({i["id"] for i in items}) == len(items)


def test_news_actionable_rule():
    assert news.ACTIONABLE.search("Applications open for 300 cost rental homes in Shankill")
    assert news.ACTIONABLE.search("LDA to open applications next week")
    assert not news.ACTIONABLE.search("Housing minister defends record")
