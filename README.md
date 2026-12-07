---
title: EYBC Scheduler
emoji: 🏀
colorFrom: yellow
colorTo: blue
sdk: docker
app_port: 7860
pinned: false
short_description: Euro Youth Basketball Cup tournament scheduler
---

# Euro Youth Basketball Cup — Tournament Scheduler

A tournament scheduling web app built for the **Euro Youth Basketball Cup** (Barcelona, Spain 🇪🇸), powered by Google OR-Tools CP-SAT for mathematically optimal placement.

Hosted version: a Hugging Face Space (`menyp/eybc-scheduler`). It updates only when a release is published; see [docs/releasing.md](docs/releasing.md). If something goes wrong, see [docs/emergency.md](docs/emergency.md).

GitHub Pages preview (UI + lower-quality JS-greedy fallback only): https://menyp.github.io/euro-basketball-scheduler/

---

## Features

- **Paste & parse** team lists by division (e.g. `Boys U12: Team1, Team2, Team3`)
- **Multi-venue support** — define venues with individual court counts and per-day blackout windows
- **CP-SAT optimal scheduling** — Google OR-Tools constraint solver finds optimal placements respecting team rest, venue rules, max-games-per-day, etc.
- **Iterative two-phase model** — RR placement, then PO placement, with PO-blocks-PO feedback loop (up to 4 iterations)
- **Multi-venue Mandatory / High-Priority rules per division** — e.g. "U18 BOYS only at Blanes + Pineda"
- **Tiered Venue Exclusivity** — Final / 3rd / Semi-final venue rules with Mandatory or High-Priority modes
- **Excel export** — multi-sheet workbook matching the Blanes 2025 organisers' format
- **Live progress banner** — see solver iteration + phase while it runs
- **Edit Mode, standings and brackets** — move games by hand, enter scores, seed the playoffs
- **Shuttle planner** — bus loads per day, slot, venue and hotel zone
- **Capacity Check** — do the divisions fit the halls and days before generating
- **Color-coded divisions** — easy to read at a glance
- **JSON snapshot** save/load for tournament drafts

---

## Getting Started

### Option 1 — use the hosted version (recommended for non-technical users)
Open the hosted version above. No install. Full CP-SAT solver quality.

### Option 2 — run locally (for developers)

```bash
git clone https://github.com/menyp/euro-basketball-scheduler.git
cd euro-basketball-scheduler

pip install -r requirements.txt

python app.py
# → opens http://localhost:5000
```

### Option 3 — UI-only preview (no Python)
Open `index.html` directly in a browser, or visit the GitHub Pages link above. The UI works, but the CP-SAT solver needs the Python backend: without it, `Generate Schedule` asks first, then can make a draft with a lower-quality JS-only greedy algorithm, labelled "not for the event".

---

## Default Sample Data

The app loads with sample data pre-filled:

**7 divisions, 88 teams** (the June 2026 shape).

**4 venues, 10 courts:**
- Blanes — 5 courts (main venue)
- Santa Susanna — 2 courts
- Palafolls — 2 courts
- Pineda — 1 court

**Tournament:** 3 days · 90-minute slots · lunch 13:30–14:30

---

## How to Use

1. **Setup tab** — tournament details, teams per division, venues and courts, days and hours, lunch, rules. Read the Capacity Check.
2. **Groups tab** — review the groups and move teams between them if needed.
3. Click **Generate**. With the server, the CP-SAT solver runs; without it, the page asks first and can make a labelled draft with the in-page fallback.
4. **Schedule tab** — the schedule by day, division or court grid; Edit Mode to move games; enter scores; Audit; exports (Excel, CSV, print, JSON); shuttle planner.
5. **Standings tab** — group tables from the scores.
6. **Bracket tab** — playoffs, filled from the standings as groups finish.

---

## Deployment

### Hugging Face Spaces (free, no card — recommended for public hosting)

1. Sign in at https://huggingface.co with GitHub OAuth.
2. **+ New Space** → SDK: **Docker** → Hardware: **CPU basic (free)** → public.
3. Add a Write-scope HF token as the `HF_TOKEN` secret of this GitHub repo. The workflow `.github/workflows/sync-to-hf.yml` pushes to the Space when a release is published (see [docs/releasing.md](docs/releasing.md)); merging to `main` does not deploy.
4. The included `Dockerfile` + `app.py` are ready to go. First build takes ~5–10 min.

See `Issue #11` for the full step-by-step.

### GitHub Pages (UI only)

GitHub Pages serves the static `index.html` only — no Python backend, so Generate can only make a labelled draft with the JS-greedy algorithm. Useful as a UI preview but not for production tournament scheduling.

---

## Project Structure

```
euro-basketball-scheduler/
├── index.html       # Single-page UI (vanilla HTML/CSS/JS, no frameworks)
├── app.py           # Flask server — serves the UI + the /api routes
├── scheduler.py     # CP-SAT solver (Google OR-Tools)
├── validator.py     # Checks a schedule against the hard rules; health report
├── requirements.txt # Python dependencies
├── Dockerfile       # HF Spaces / Cloud Run deploy
├── tests/           # Python tests (tests/python) and page tests (jsdom)
├── tools/           # check_all.py and reference scripts
├── docs/            # releasing, decisions, archive
└── README.md
```

---

## Built With

- **Frontend:** Vanilla HTML, CSS, JavaScript — no frameworks
- **Backend:** Python 3 + Flask (`app.py`)
- **Solver:** Google OR-Tools CP-SAT
- **Production WSGI:** Gunicorn
- **Designed for the** [Euro Youth Basketball Cup](https://www.eurobasketballcup.com)

---

## Contributing & testing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the testing methodology — Python
(`pytest`) + JavaScript (jsdom-driven `index.html` smoke tests) — and the CI
guardrails that gate every change.

---

## License

No licence is granted. The code is public so it can be read, but it may not be copied or reused without the owner's permission.
