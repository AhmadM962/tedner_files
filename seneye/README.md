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

**Keep `seneye\` out of the public GitHub repo.** It holds competitor and price analysis.
