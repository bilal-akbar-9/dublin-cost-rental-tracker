"""Whole runs on saved pages: first run, then a second run where Semple Woods has closed."""
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote_plus

import yaml

from tracker import notify, run
from tracker.http import FixtureFetcher
from tracker.sources import news, portal, providers

FX = Path(__file__).parent / "fixtures"
REPO = Path(__file__).resolve().parents[1]


def mapping(p1="portal_list_p1.html"):
    cfg = yaml.safe_load((REPO / "config.yaml").read_text())
    api = providers.RESPOND_API
    return {
        portal.LIST_URL: p1,
        portal.LIST_URL + "?page=2": "portal_list_p3.html",
        portal.LIST_URL + "?page=3": "portal_list_last.html",
        portal.SOON_URL: "portal_coming_soon.html",
        portal.CAL_URL: "portal_calendar.html",
        "https://newstarterhomes.ie/rent/semp/": "portal_detail_semp.html",
        "https://newstarterhomes.ie/rent/harmen/": "portal_detail_harmen.html",
        providers.CLUID_URL: "cluid_list.html",
        "https://www.cluid.ie/property/oscar-traynor-woods-phase-two/": "cluid_detail_otw2.html",
        f"{api}/categories?per_page=100&_fields=id,name,slug,count": "respond_categories.json",
        f"{api}/posts?categories=33&per_page=20&_fields=id,date,modified,slug,link,title,excerpt": "respond_closed.json",
        providers.CIRCLE_URL: "circle_list.html",
        providers.OAKLEE_NEWS: "oaklee_news.html",
        "https://www.oaklee.ie/news/applications-reopen-for-one-bedroom-cost-rental-apartments-at-the-sidings-adamstown":
            "oaklee_article_sidings.html",
        "https://www.oaklee.ie/news/applications-open-for-68-cost-rental-homes-at-harman-s-rest-donabate":
            "oaklee_article_harman.html",
        providers.TUATH_URL: "lda_challenge.html",  # stands in for a bot-check page
        providers.LDA_URL: "lda_list.html",
        news.FEED.format(q=quote_plus(cfg["news"]["query"])): "news.xml",
    }


def setup_root(tmp_path):
    (tmp_path / "data").mkdir()
    shutil.copy(REPO / "config.yaml", tmp_path / "config.yaml")
    shutil.copy(REPO / "data" / "pipeline.yaml", tmp_path / "data" / "pipeline.yaml")
    return tmp_path


def test_two_runs(tmp_path, capsys):
    root = setup_root(tmp_path)
    args = SimpleNamespace(site=str(tmp_path / "site"), dry_run=True, full=False)

    # ---- run 1 (first run)
    n1 = notify.Notifier(dry_run=True)
    f1 = FixtureFetcher(mapping(), FX)
    assert run.run(args, fetcher=f1, notifier=n1, root=root) == 0
    state = json.loads((root / "data" / "state.json").read_text())
    status = json.loads((root / "data" / "status.json").read_text())
    S = state["schemes"]

    assert status["portal"]["ok"] and status["portal"]["count"] >= 15
    assert status["tuath"]["blocked"] and not status["tuath"]["ok"]
    for src in ("cluid", "respond", "circle", "oaklee", "lda", "news"):
        assert status[src]["ok"], (src, status[src])

    semp = S["portal:semp"]
    assert semp["status"] == "open" and semp["provider"] == "Tuath Housing"
    assert semp["closes"] == "2026-12-23T14:00+00:00"
    assert semp["commute"]["station"] == "Donabate"
    assert semp["issue"]  # an alert was opened
    # every stored time carries the Irish timezone, so browsers abroad show it correctly
    for v in S.values():
        for k in ("opens", "closes"):
            assert v.get(k) is None or v[k][-6] in "+-", (v["id"], k, v[k])
    # Only the Dublin scheme alerts; Greville Park (Westmeath) does not.
    opened = [t for kind, t in n1.log if kind == "open"]
    assert len(opened) == 1 and opened[0].startswith("Open now: Semple Woods")
    # Oaklee and LDA listings fold into the portal records instead of duplicating them
    assert any(a.startswith("oaklee:") for a in S["portal:harmen"]["aliases"])
    assert not [k for k in S if k.startswith(("oaklee:", "lda:", "cluid:"))]
    # Coolock is on the avoid list
    assert "Coolock" in S["portal:oscar"]["avoid_hits"]

    site = tmp_path / "site"
    html = (site / "index.html").read_text()
    assert "Semple Woods" in html and "Being built" in html
    ics = (site / "calendar.ics").read_text()
    assert "Applications close: Semple Woods" in ics.replace("\r\n ", "")
    assert "<rss" in (site / "feed.xml").read_text()

    # ---- run 2: Semple Woods now shows as closed on the portal
    p1 = (FX / "portal_list_p1.html").read_text()
    i = p1.index('<article class="property open df oh pr"><h3>Semple Woods')
    j = p1.index("</article>", i)
    card = p1[i:j].replace("property open", "property closed").replace("Applications Open", "Applications Closed")
    closed_p1 = p1[:i] + card + p1[j:]
    alt = tmp_path / "fx"
    shutil.copytree(FX, alt)
    (alt / "portal_list_closed.html").write_text(closed_p1)
    n2 = notify.Notifier(dry_run=True)
    f2 = FixtureFetcher(mapping("portal_list_closed.html"), alt)
    assert run.run(args, fetcher=f2, notifier=n2, root=root) == 0
    S2 = json.loads((root / "data" / "state.json").read_text())["schemes"]
    assert S2["portal:semp"]["status"] == "closed"
    assert ("close", f"#{semp['issue']}") in n2.log
    assert not [t for k, t in n2.log if k == "open"]  # no new alerts
    assert len(S2) == len(S)  # history kept
    # quick run read far fewer pages than the first
    assert f2.count < f1.count


def test_portal_outage_does_not_close_anything(tmp_path):
    root = setup_root(tmp_path)
    args = SimpleNamespace(site=str(tmp_path / "site"), dry_run=True, full=False)
    run.run(args, fetcher=FixtureFetcher(mapping(), FX), notifier=notify.Notifier(dry_run=True), root=root)
    before = json.loads((root / "data" / "state.json").read_text())["schemes"]

    broken = mapping()
    del broken[portal.LIST_URL]  # portal unreachable
    n = notify.Notifier(dry_run=True)
    code = run.run(args, fetcher=FixtureFetcher(broken, FX), notifier=n, root=root)
    after = json.loads((root / "data" / "state.json").read_text())["schemes"]
    assert code == 1  # the job is marked failed so GitHub emails about it
    assert after["portal:semp"]["status"] == "open"
    assert not [x for x in n.log if x[0] == "close"]
    assert len(after) == len(before)
