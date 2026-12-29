# ufc-elo

Custom UFC Elo engine for pound-for-pound and divisional rankings, with GOAT case studies.

Scrapes every UFC bout from [ufcstats.com](http://ufcstats.com), replays fight history chronologically, and produces multi-dimensional Elo ratings — global pound-for-pound and per-division — with monthly snapshots for analysis and visualization.

For the full design rationale (carry-over rules, finish multipliers, loss penalty, Khabib vs Jones), see [docs/blog.md](docs/blog.md).

## Features

- **Fight database** — normalized fighter and fight records from 1993 to present
- **Multi-dimensional Elo** — parallel P4P and divisional ratings per fighter
- **Tunable model** — all constants in `config/config.json` (K-factor, loss penalty, result multipliers)
- **Historical snapshots** — forward-filled monthly time series for any point in time
- **Analysis notebook** — division and P4P timeline plots
- **P4P animation** — bar-chart-race MP4 of top-10 evolution since 2020
- **Weekly updates** — incremental scrape script with optional git commit/push

## Project structure

```
ufc-elo/
├── config/config.json       # Elo parameters
├── data/
│   ├── fighters.csv           # fighter IDs and names
│   ├── fights.csv             # bout results
│   └── historical_elo_snapshots.csv
├── docs/                      # GitHub Pages static site
│   ├── index.html             # rankings (top 10 per division + P4P)
│   ├── fighter.html           # fighter profile
│   ├── css/, js/
│   └── data/                  # generated JSON (run build_site.sh)
├── docs/blog.md               # design write-up
├── notebooks/elo_analysis.ipynb
├── output/                    # generated MP4s (gitignored)
├── scripts/
│   ├── weekly_update.sh
│   └── build_site.sh          # rebuild Elo + export site data
└── src/
    ├── scrape_ufcstats.py
    ├── elo_engine.py
    ├── export_static_site.py  # JSON export for GitHub Pages
    └── generate_elo_animation.py
```

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

`generate_elo_animation.py` requires [ffmpeg](https://ffmpeg.org/) on your PATH.

## Usage

Run all commands from the repository root.

### Scrape fight data

```bash
# Full audit of every completed event and backfill of missing bouts
python src/scrape_ufcstats.py --mode full

# Fetch new/unverified events and recheck the most recent cards
python src/scrape_ufcstats.py --mode incremental
```

The first run also audits historical events and records each card's complete list of bout IDs in `data/scrape_state.json`. Allow roughly 20–30 minutes for this initial audit. Later incremental runs can skip verified older cards, but never stop just because one bout is already present. Failed fetches, unexpected pages, and incomplete cards fail the command and print diagnostics instead of reporting a successful update.

Existing bouts absent from the event index are checked through their individual fight pages to recover and verify the complete parent card, including Road to UFC tournament bouts. These unlisted cards remain in future audits; stored bouts are never deleted merely because the index omits them.

Road to UFC participants' source histories are also checked for earlier or newer tournament cards. Newly discovered cards add their participants to the audit, so the complete connected tournament history is verified even when those cards are absent from the main index.

### Compute Elo ratings

```bash
python src/elo_engine.py
```

Writes `data/historical_elo_snapshots.csv`. Re-run after changing `config/config.json` to recalculate the full history.

### Analyze and visualize

```bash
jupyter notebook notebooks/elo_analysis.ipynb
```

### Generate P4P animation

```bash
python src/generate_elo_animation.py
```

Output: `output/elo_evolution_2020.mp4`

### Build the GitHub Pages site

```bash
chmod +x scripts/build_site.sh
./scripts/build_site.sh
```

This recomputes Elo snapshots and exports JSON into `docs/data/` for the static site in `docs/`.

**Enable GitHub Pages:** repo Settings → Pages → Build from branch `main`, folder `/docs`.

The site includes:

- **Main page** — top 10 per weight class and P4P, with modes for *Current* ratings (a rated fight in that division within two years; P4P accepts any division), *Historical* ratings (all fighters kept), and *Peak performance* (each fighter's highest-ever Elo)
- **Fighter profiles** — P4P/division rank chart over time, full fight history with Elo changes. Hover or focus a change for 2 seconds to see the formula alongside the fight's actual inputs.

Profile charts default to a two-year activity filter. Both lines break during inactivity; the underlying Elo values stay unchanged. Filtered ranks are recalculated each month using eligible fighters in that division (any division for P4P). Disable the filter to see the complete Elo line and all-fighter ranks. Monthly points use month-end activity, capped at the latest fight date for the final month.

Preview locally with any static server (ES modules require HTTP):

```bash
python -m http.server 8000 --directory docs
# open http://localhost:8000
```

### Incremental updates

After new fights are scraped, update only what changed:

```bash
./scripts/update_data.sh
```

This verifies event coverage, updates Elo, and refreshes the site. New fights after the existing history use the incremental path. Backfilled historical fights trigger a full Elo replay and refresh every fighter profile, because the restored results can affect later opponents and ranking histories.

To trigger the same pipeline on GitHub: **Actions → Update UFC data and site → Run workflow**. Choose `full` to audit every completed card again, or leave `incremental` selected for a normal update. Scraper failures stop the workflow before ratings are rebuilt or data is committed. Download `scraper-diagnostics` from the run for errors and verified event coverage.

After committing updated data, the workflow explicitly requests a Pages build so the published site receives the new JSON too.

The site's “Data as of” date is the latest stored fight date. Chart snapshots still use the first day of each month.

Ranking belt badges show current titleholders from UFC's official rankings, refreshed by the GitHub update workflow. A division shows its own belt; P4P shows every division title the fighter currently holds. Gold denotes undisputed titles and silver denotes interim titles. The tooltip names each title, including in historical/peak ranking views. To refresh locally, run `python src/update_champions.py`.

The profile's rank line turns gold during historical divisional title reigns (any division for P4P), including interim titles. Reign dates come from the sourced championship lineage, including vacancies and stripping dates; monthly points use the same month-end sampling as the activity filter. The Elo values and activity gaps are unaffected. Refresh the history feed with `python src/update_title_reigns.py` after refreshing current champions.

### Weekly automated update

```bash
./scripts/weekly_update.sh
```

Incremental scrape, then commits and pushes `data/fighters.csv` and `data/fights.csv` if changed.

Cron example (Mondays at 6:00 AM):

```bash
0 6 * * 1 /path/to/ufc-elo/scripts/weekly_update.sh >> /path/to/ufc-elo/scrape.log 2>&1
```

## Model parameters

| Parameter | Default | Role |
|-----------|---------|------|
| `STARTING_ELO` | 1000 | Baseline for new fighters and division debuts |
| `BASE_K_FACTOR` | 32 | Rating movement per fight |
| `LOSS_MULTIPLIER` | 1.5 | Losses cost 1.5× what wins gain |
| `DEBUT_CARRY_OVER_PCT` | 0.90 | Cross-division reputation transfer (floor at 1000) |
| `RESULT_MULTIPLIERS` | 0.7–1.3 | Finish-quality scaling (KO/sub > decisions) |

## Data sources

Fight and fighter data from [ufcstats.com](http://ufcstats.com). Scraping uses a 1.5s delay between requests.

## License

Personal project — use and adapt as you like.
