# Dublin cost rental tracker

A personal tracker for **cost rental** homes in Dublin and the commuter belt. Every 30 minutes it
checks the government portal and the housing bodies' own sites, keeps everything on one page,
and emails you (through GitHub) when a scheme opens, shortly before it closes, and when a new
announcement appears.

**Dashboard:** https://bilal-akbar-9.github.io/dublin-cost-rental-tracker/

## What you get

| | |
|---|---|
| **Dashboard** | Open now, coming soon, schemes being built, recent news, recently closed. Filters for area, commute time to NCI, max rent and your avoid list. |
| **Email alerts** | A GitHub issue for each scheme that opens in Dublin, Kildare, Meath or Wicklow, mentioning `@bilal-akbar-9`, so GitHub emails you. A reminder comment 48 hours before it closes. The issue closes itself when applications end. |
| **Calendar** | `calendar.ics` on the dashboard: subscribe in Google Calendar, Outlook or your phone to see every opening and closing date, with a reminder the day before. |
| **RSS** | `feed.xml` for a feed reader. |
| **Commute estimate** | Rough time to NCI (Mayor Square) from each scheme's map point: walk to the nearest DART, rail or Luas stop, wait, scheduled train time from Irish Rail's timetable, then on to NCI. Buses are ignored. |

## Sources

| Source | How | Notes |
|---|---|---|
| [newstarterhomes.ie](https://newstarterhomes.ie/rent/) (Housing Agency portal) | list, coming-soon, calendar and scheme pages | Main source. Councils, housing bodies and the LDA all advertise here. |
| [Clúid](https://www.cluid.ie/cost-rental/) | listing and scheme pages | Sometimes opens re-lets before the portal. |
| [Respond](https://www.respond.ie/cost-rental/) | its public WordPress feed | |
| [Circle VHA](https://circlevha.ie/cost-rental/) | listing page | |
| [Oaklee](https://www.oaklee.ie/news) | "applications open" news posts | |
| [LDA](https://lda.ie/homes/lda-cost-rental) | listing and scheme pages | Often shows automated visitors a bot check; then the tracker uses its last good result and the portal. Some LDA re-lets appear only here. |
| [Tuath](https://tuathhousing.ie/cost-rental/) | listing page | Blocks automated visitors; covered through the portal. |
| Google News | RSS search | Early warnings: "applications open next week", new schemes. |
| [data/pipeline.yaml](data/pipeline.yaml) | curated by hand | Schemes under construction, with expected dates and how to get ready. |

The tracker identifies itself honestly, waits between requests and never tries to get around a
site's bot check. Cost Rental Radar (costrentalradar.ie) was used as the reference when testing.

## Using it

- **Check now:** dashboard button, or *Actions → Check for cost rental → Run workflow*.
- **Change settings:** edit [`config.yaml`](config.yaml) on GitHub (pencil icon) and commit. You can
  change the alert counties, the commute limit, the avoid list, the max rent and the closing reminder.
- **Add a scheme you heard about:** add it to [`data/pipeline.yaml`](data/pipeline.yaml).
- **Email:** GitHub emails you about issues in your own repo. If alerts don't arrive, check
  *GitHub → Settings → Notifications → Email* and that you're watching this repo.

If a source stops working three runs in a row (usually a site redesign), the tracker opens a
"Source check failing" issue. Its parser is in `tracker/sources/`, and tests with saved copies of
the real pages are in `tests/`. Save a fresh copy of the page into `tests/fixtures/`, run
`python -m pytest`, and fix what broke.

## Running it yourself

```bash
pip install -r requirements.txt pytest
python -m pytest -q                 # 48 tests on saved real pages
python -m tracker.run --dry-run     # live check, prints alerts instead of opening issues
open site/index.html
```

Re-build the station and timetable table with `python scripts/build_stations.py --live`.

## Before you apply

Cost rental is for households with net income under €66,000 (Dublin), no home of their own and no
social housing support, who can afford the rent (usually about 35% or less of net income). Applicants
must be living in Ireland, and at least one provider (Oaklee) says people on tourist or study visas
don't qualify, so check your residency status with the provider. Windows usually last about a
week and homes go by lottery, so keep your documents ready.
