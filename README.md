# 🔎 Israeli Local Service Benchmark

> **Benchmark the top-rated Israeli service websites, with data, not guesses.**

![Node.js](https://img.shields.io/badge/Node.js-%E2%89%A520-339933?logo=node.js&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-strict-3178C6?logo=typescript&logoColor=white)
![Playwright](https://img.shields.io/badge/Playwright-Chromium-2EAD33?logo=playwright&logoColor=white)
![Zod](https://img.shields.io/badge/Validation-Zod-3E67B1)

---

## 🎯 Why this exists

We are designing a website builder for **local Israeli service businesses** (locksmiths, barbers, carpenters, …). Before we design templates and UX flows, we want to know what the businesses that *already* win customers actually do on their websites: where the phone number sits, whether WhatsApp is above the fold, which sections come first, which CTAs they use, and which colors and fonts they pick.

This CLI answers that question. It:

1. finds the best-rated independent businesses on Google Places,
2. deep-scrapes their websites in a mobile and a desktop browser,
3. turns everything into structured JSON, screenshots, and a benchmark report.

---

## 🧭 How it works

```mermaid
flowchart LR
    A[🗺️ Collector<br/>Google Places API] -->|targets.json| B[🕷️ Deep Scraper<br/>Playwright Chromium]
    B -->|analysis.json + PNGs| C[📊 Aggregator]
    C --> D[📄 REPORT.md<br/>📦 summary.json]
```

| Step | Command | Reads | Writes |
|---|---|---|---|
| 1. Collector | `npm run collect` | Google Places API | `output/targets.json` |
| 2. Deep Scraper | `npm run scrape` | `output/targets.json` | `output/<category>/<domain>/` |
| 3. Aggregator | `npm run report` | every `analysis.json` | `output/summary.json`, `output/REPORT.md` |
| All of the above | `npm run all` | | |

---

## 🏷️ Verticals & sampling strategy

Three verticals, each split into **sub-niches with equal quotas**, so one profession can't dominate the statistics.

| Vertical | Sub-niche (`subNiche`) | Hebrew search term | Quota |
|---|---|---|---|
| `emergency` | `plumbers` | אינסטלטור | 4 |
| | `locksmiths` | מנעולן | 4 |
| | `ac-technicians` | טכנאי מזגנים | 4 |
| | `electricians` | חשמלאי | 4 |
| | `pest-control` | מדביר | 4 |
| `appointments` | `barbers` | מספרת גברים | 5 |
| | `cosmeticians` | קוסמטיקאית | 5 |
| | `nail-technicians` | בניית ציפורניים | 5 |
| | `brow-artists` | עיצוב גבות | 5 |
| `portfolio` | `carpenters` | נגר | 5 |
| | `aluminum-pergolas` | מתקין פרגולות אלומיניום | 5 |
| | `cleaning-companies` | חברת ניקיון | 5 |
| | `moving-companies` | חברת הובלות | 5 |

Each search is `<search term> ב<city>` across 7 cities: תל אביב, ירושלים, חיפה, ראשון לציון, באר שבע, פתח תקווה, נתניה.

### Quality filters

A place is kept only if it passes **all** of these:

- ✅ has a `websiteUri`
- ✅ `rating ≥ 4.5`
- ✅ `userRatingCount ≥ 35`
- ✅ is an **independent** site: directories and social or listing hosts are excluded (Facebook, Instagram, TikTok, YouTube, Google, LinkedIn, WhatsApp links, Waze, Linktree, Easy, Midrag, B144, D.co.il, Zap, and more)

Duplicates are removed by normalized domain (`www.` and paths stripped). Candidates are ranked by `rating × log10(reviews + 1)`.

---

## 🚀 Quick start

### Prerequisites

- **Node.js 20+**
- A **Google Cloud API key** with the **Places API (New)** enabled

### Install

```bash
npm install
npm run install-browser        # same as: npx playwright install chromium
```

### Configure

```bash
cp .env.example .env           # on Windows PowerShell: Copy-Item .env.example .env
```

Then open `.env` and set your key:

```ini
GOOGLE_PLACES_API_KEY=your-key-here
```

| Variable | Required | Used by | Description |
|---|---|---|---|
| `GOOGLE_PLACES_API_KEY` | ✅ yes (for `collect` / `all`) | `src/collector.ts` | Places API (New) key. Sent as the `X-Goog-Api-Key` header. |
| `ANTHROPIC_API_KEY` | ❌ optional | nothing yet | Reserved for future LLM-based analysis. The current code does not read it. |
| `SCRAPER_OUTPUT_DIR` | ❌ optional | `src/config.ts` | Write output to another folder instead of `output/` (useful for dry runs). Set it in the shell environment for one command. |

> [!WARNING]
> Never commit `.env`. The repository's `.gitignore` already excludes `.env`, `output/`, and `node_modules/`.

---

## 🖥️ CLI commands

### The four npm scripts

| Command | What it does | Needs API key? |
|---|---|---|
| `npm run collect` | Step 1: find targets and write `output/targets.json` | ✅ yes |
| `npm run scrape` | Step 2: scrape and analyze every target | ❌ no |
| `npm run report` | Step 3: build `summary.json` and `REPORT.md` | ❌ no |
| `npm run all` | Steps 1 → 2 → 3 in sequence | ✅ yes (unless `--skip-collect`) |

### Flags

Pass flags after `--`, for example `npm run all -- --fresh`.

| Command | Flag | Effect |
|---|---|---|
| `collect` | `--plan-only` | Print the quota status per sub-niche. No API calls, no file changes. |
| `collect` | `--fresh` | Ignore existing targets and search again. The old file is copied to `targets.backup.json`. |
| `scrape` | `--force` | Re-scrape sites even if a usable `analysis.json` exists. |
| `scrape` | `--fresh` | Re-scrape everything and clear the old scrape log and `error.log`. |
| `scrape` | `--category=<name>` | Only one vertical (`emergency`, `appointments`, `portfolio`). |
| `scrape` | `--domain=<domain>` | Only one site, e.g. `--domain=example.co.il`. |
| `report` | `--all-sites` | Include every scraped site, skipping the sub-niche balancing. |
| `all` | `--fresh` | Start over: search and scrape everything, reuse nothing. |
| `all` | `--resume` | Continue: keep collected targets and scraped sites, fill in the rest. |
| `all` | `--skip-collect` | Skip step 1 and reuse the existing `targets.json` (no API cost). |

> [!TIP]
> Without `--fresh` or `--resume`, `npm run all` asks you in an interactive terminal whenever a previous run exists (`r` = resume, `f` = fresh). Non-interactive runs, such as CI or piped output, default to resume.

> [!NOTE]
> `--category` and `--domain` work only with `npm run scrape`. `npm run all` always scrapes the full target list.

### Examples

```bash
# First full run
npm run all

# Quota check (no API calls)
npm run collect -- --plan-only

# Re-scrape one site after fixing the detector
npm run scrape -- --domain=example.co.il --force

# Rebuild the report from what is already scraped
npm run report

# Dry run into a scratch folder (nothing touches output/)
SCRAPER_OUTPUT_DIR=./scratch npm run all -- --skip-collect
```

On Windows PowerShell, set the variable with `$env:SCRAPER_OUTPUT_DIR = ".\scratch"` before running the command.

---

## 📁 Output directory structure

```text
output/
├── targets.json            # Step 1: selected businesses, with sub-niche and quality data
├── targets.backup.json     # previous targets.json, kept when collect runs with --fresh or adds new targets
├── scrape-log.json         # status per site: Pending / Processing / Completed / Failed
├── error.log               # one line per failed site, with error code and attempt count
├── summary.json            # machine-readable benchmark (all metrics)
├── REPORT.md               # executive-ready Markdown report
├── emergency/
│   └── example.co.il/      # one folder per site: <category>/<normalized-domain>/
│       ├── analysis.json   # everything extracted from the site (see below)
│       ├── mobile_fold.png # 390×844, first screen
│       ├── mobile_full.png # 390×844, full page
│       └── desktop_fold.png# 1440×900, first screen
├── appointments/
└── portfolio/
```

Folder names are always lowercase and contain no spaces, so paths are predictable across platforms.

---

## 🔬 What gets extracted

Every site produces one `analysis.json`, validated against the Zod schema in `src/schema.ts` before it is written.

- **🔍 SEO & structure**
  - `<title>` and meta description
  - the first visible `<h1>` with its computed font size in px
  - all `<h2>` and `<h3>` texts (duplicates from sliders removed)
  - JSON-LD schema markup and its `@type` values
- **👀 Above the fold** (mobile viewport, 844 px)
  - whether the H1, click-to-call, WhatsApp, a lead form, and hero media are visible
- **🧩 Section map**
  - top-to-bottom sections: `Hero`, `ServicesPricing`, `Gallery`, `Reviews`, `About`, `Faq`, `ServiceAreas`, `ContactMap`, `Footer`, or `Unknown`
  - detected from headings, id/class names, and structural cues (star ratings, ₪ amounts, image grids, forms, maps, accordions)
- **🎯 Conversion CTAs**
  - visible buttons and links with their text, `href`, background and text colors, and whether they are above the fold
  - each CTA is classified as `ClickToCall`, `Whatsapp`, `Email`, `Navigation`, `Booking`, `Quote`, or `Generic`
  - accessibility toggles, skip links, menu icons, social links, and form submit buttons are filtered out
- **📌 Floating elements**
  - fixed or sticky elements pinned to the bottom or sides (chat bars, WhatsApp and call buttons)
  - sticky site headers that merely contain a phone link are not counted as floating buttons
- **📞 Contacts**
  - Israeli phone numbers (`05x`, `0[2-9]`, `1-700/800/599`, `*NNNN`) from `tel:` links and page text
  - WhatsApp links, `mailto:` addresses, and Waze or Google Maps links
- **🧰 Tech stack & accessibility**
  - CMS or builder: WordPress, Elementor, Wix, Webflow, Shopify, or Custom
  - booking systems: Cal, Calendly, Wix Bookings, Booksy, SimplyBook, Plik, Tor4You
  - accessibility widgets: Enable, UserWay, EqualWeb, NagishLi, Sitelinx, Ally, accessiBe, WP Accessibility, One Click Accessibility, Sogo, OneTap, or a generic "נגישות" trigger
  - gallery image count, forms with field types and placeholders, pricing visibility, map embeds, FAQ presence
- **🎨 Design tokens**
  - body background, card surface, primary text, and primary CTA colors
  - heading and body font families
- **🗺️ Navigation & sitemap**
  - internal nav links, categorized into pages such as אודות, שירותים, גלריה, מחירון, אזורי שירות, המלצות, צור קשר, שאלות נפוצות, and בלוג
  - sitemap page count, when `sitemap.xml` exists

---

## 🛠️ Troubleshooting & tips

### Playwright timeouts (`TIMEOUT_ERROR`)

Each site gets a **25-second budget per attempt**, with one retry. Slow sites are common when three run in parallel.

- Check `output/error.log`. Each line shows the category, domain, error code, and attempt count.
- Retry just the failures with `npm run scrape -- --domain=<domain> --force`.
- If the same sites keep timing out, they are usually slow by design. Accept the gap rather than raising the timeout blindly.

### `BLOCKED_ACCESS`

Sites that answer with HTTP 401, 403, 429, or 503, or show a bot-challenge page, are logged as blocked and skipped. There is no bypass, by design.

### Google Places API

- `npm run collect` needs `GOOGLE_PLACES_API_KEY` with **Places API (New)** enabled, and billing active on the project.
- Each query can use up to 2 pages. A full collection runs about 91 queries (5 + 4 + 4 service terms × 7 cities), up to 2 pages each.
- Use `--plan-only` first to see how many targets are still missing, and fill only those.
- A `403` or `401` from Places stops the whole collection run, because the key itself is the problem.

### Reading `error.log`

```text
2026-12-01T12:06:21.555Z | appointments/rosh-katzuz.co.il | TIMEOUT_ERROR | attempts=2 | TIMEOUT_ERROR: exceeded scrapeTimeoutMs=25000
```

Only failed sites are listed. A `--fresh` scrape clears the file.

### Heuristics need a human eye

Section labels, CTA kinds, and color groups are heuristics. Before drawing conclusions, open a few `mobile_fold.png` files next to their `analysis.json`.

> [!NOTE]
> The analysis is a snapshot of the homepage at scrape time. Sites change, so re-scrape with `--force` before publishing results.

---

## 📜 License

Private project. Not published under an open-source license.
