# SenEye: Jordan public-sector IT intelligence for Seniors IT

SenEye covers every entity that buys through JONEPS. It rates each tender against Seniors IT's portfolio, and it shows the market, competitors, renewals and Seniors IT's own record.

## The files you edit

| File | What it is |
|---|---|
| `profile.yaml` | Seniors IT's solution areas, partner vendors, other brands, out-of-scope words. This decides each tender's fit. |
| `accounts.csv` | Every JONEPS entity, with its category, account manager, manager's email and whether it's a named account. Open it in Excel and save it as **CSV UTF-8**. |

## How fit works (`fit.py`)

| Fit | Meaning |
|---|---|
| **core** | A solution area Seniors IT sells (firewall, EDR, backup, servers, Wi-Fi, pen-testing…), or a partner brand is named. |
| **adjacent** | IT infrastructure or cyber, but not a partner brand (e.g. Cisco switches, Oracle licences). Still worth a look. |
| **peripheral** | Only out-of-scope IT: PCs, printers, CCTV, software development. |
| **non_it** | Nothing IT. Hidden. |

**In scope always wins.** A tender for "switches + cabling + server room" stays core, with a note saying "partner needed: cabling, server room / civil". Out-of-scope words only decide a tender's fit when it has nothing in scope.

## Run order (on your PC)

```powershell
cd C:\tender-monitor
pip install requests beautifulsoup4 lxml pyyaml pypdf pandas

python seneye\harvest_awards.py     # fetch bidders/awards/documents for new in-scope tenders (resumable)
python seneye\parse_awards.py       # downloads -> data\*.csv
python seneye\entities.py           # refresh accounts.csv (keeps your edits)
python seneye\build_intel.py        # data -> intel\*.csv
```

## Outputs in `intel\`

| File | Use |
|---|---|
| `tenders.csv` | Every IT tender, with fit, entity, account manager, awarded value and Seniors IT's result |
| `coverage.csv` | Per entity (2025–26): IT tenders and value, Seniors IT bids and wins, main winner |
| `competitors.csv` | Per company: bids, wins, win rate, value won, top entities and brands, times it beat Seniors IT |
| `seniors_it.csv` | Every Seniors IT bid: result, price rank, gap to the winner, lost-while-cheapest |
| `installed_base.csv` | Per entity: brand × solution area, last purchase, incumbent |
| `renewal_forecast.csv` | Licences and support contracts coming up for renewal, with the incumbent and last price |
| `market.csv` | Awarded value by solution area and year |

## Weekly run

`seneye\overnight_pipeline.ps1 -SkipBudget -Publish` runs every step in order. Two steps were added on 26 December 2026:

| Script | What it adds |
|---|---|
| `harvest_wb_plans.py` | World Bank procurement plans: IT purchases before they are advertised, in `donors\wb_plans.csv` |
| `tech_stage.py` | Bidders dropped at the technical stage of two-envelope tenders, in `data\tech_stage.csv` |

## After every monitor run

`run_monitor.ps1` ends with `daily_site.py`, which updates two files on the site and pushes them. It sends no e-mail.

| File on the site | What it is |
|---|---|
| `data/tender_pages.json` | One page per open in-scope tender, made by `build_tender_pages.py`: dates, bonds, what bidders must show, who usually bids. Read by fixed rules, with the page and the words found |
| `data/heartbeat.csv` | When the monitor last ran, and last ran well |

A GitHub job in the SenEye repo, `monitor-alarm.yml`, reads the heartbeat at 17:00 every day. It opens an issue when the last good run is more than 30 hours old, and closes it when the monitor is back. It works even when the PC is off.

## Corrections kept by hand

| File | Use |
|---|---|
| `renewal_links.csv` | Old contract and the tender that replaced it, when the titles are too different to match |
| `term_evidence.csv` | Contract length read from the documents, when the automatic reading was wrong or missing |
| `notice_deadlines.csv` | Real closing dates, when a website only shows the date its page expires |

In `award_lines.csv`, `line_brands` lists every brand sold in one line. Some awards price several brands together, so don't credit the full amount to one of them.

## What the tender documents show

From `doc_intel\`, using JONEPS data to 10 December 2026:

- The incumbent kept 26 of 29 repeat contracts, and 17 of the 29 had one bidder.
- The cheapest bid won 104 of 149 contested tenders with one winner: 51 of 59 with two bidders, 19 of 45 with four or more.
- In 24 two-envelope tenders, 48 of 101 bidders never had their price opened.
- 89 of 296 tender documents from 2025-26 ask for a vendor partner status or a manufacturer's authorisation.
- 53 of 407 planned purchases due before October 2026 could be matched to a tender.

The scripts in `doc_intel\` were one-off readings, kept to show how these figures were made. The weekly run does not use them.

## What stays out of this public repo

Equipment models and end-of-support dates by public body, Qatar data, `.env`, and any internal Seniors IT data. `.gitignore` covers the known file names.
