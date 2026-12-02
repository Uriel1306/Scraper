# 🔎 Israeli Local Service Benchmark

> **Benchmark the top-rated Israeli service websites, with data, not guesses.**

![Node.js](https://img.shields.io/badge/Node.js-%E2%89%A520-339933?logo=node.js&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-strict-3178C6?logo=typescript&logoColor=white)
![Playwright](https://img.shields.io/badge/Playwright-Chromium-2EAD33?logo=playwright&logoColor=white)
![Zod](https://img.shields.io/badge/Validation-Zod-3E67B1)
![Python](https://img.shields.io/badge/Python-%E2%89%A53.10-3776AB?logo=python&logoColor=white)
![Gemini](https://img.shields.io/badge/Gemini-3.6%20Flash-4285F4?logo=googlegemini&logoColor=white)

---

## 🎯 Why this exists

We are designing a website builder for **local Israeli service businesses** (locksmiths, barbers, carpenters, …). Before we design templates and UX flows, we want to know what the businesses that *already* win customers actually do on their websites: where the phone number sits, whether WhatsApp is above the fold, which sections come first, which CTAs they use, and which colors and fonts they pick.

This CLI answers that question. It:

1. finds the best-rated independent businesses on Google Places,
2. deep-scrapes their websites in a mobile and a desktop browser,
3. turns everything into structured JSON, screenshots, and a benchmark report,
4. looks at the screenshots with Gemini, groups the sites into **design-and-UX archetypes**, and writes Hebrew design blueprints (the `visual_intelligence` module).

---

## 🧭 How it works

```mermaid
flowchart LR
    A[🗺️ Collector<br/>Google Places API] -->|targets.json| B[🕷️ Deep Scraper<br/>Playwright Chromium]
    B -->|analysis.json + PNGs| C[📊 Aggregator]
    C --> D[📄 REPORT.md<br/>📦 summary.json]
    B -->|screenshots + analysis.json| E[👁️ Visual Intelligence<br/>Gemini + CLIP]
    E --> F[🧩 Archetype blueprints<br/>🖼️ visual_clusters.html]
```

| Step | Command | Reads | Writes |
|---|---|---|---|
| 1. Collector | `npm run collect` | Google Places API | `output/targets.json` |
| 2. Deep Scraper | `npm run scrape` | `output/targets.json` | `output/<category>/<domain>/` |
| 3. Aggregator | `npm run report` | every `analysis.json` | `output/summary.json`, `output/REPORT.md` |
| All of steps 1–3 | `npm run all` | | |
| 4. Visual Intelligence | `python -m visual_intelligence` | every `output/<category>/<domain>/` folder | `visual_intelligence/results/` |

> [!NOTE]
> Step 4 is a separate Python stage that you run after the scraper. `npm run all` covers steps 1–3 only.

### 👁️ Inside the visual intelligence stage

`visual_intelligence/` is a Python package that lives in this repository. It reads the scraper's folders, so nothing is configured twice: it uses the same `.env`, the same `output/` folder, and the scraper's own blacklist.

```mermaid
flowchart LR
    A[📂 Site folders<br/>output/&lt;category&gt;/&lt;domain&gt;] --> B[🚫 Exclusions<br/>stores · portals · dead domains]
    B --> C[🖼️ Image slicing<br/>fold + ≤4 slices + wireframe]
    C --> D[🤖 Gemini<br/>structured JSON, cached]
    C --> E[🧬 CLIP embeddings]
    D --> F[🧮 Features<br/>CTA · copy · UX · sections]
    E --> G[🔗 Clustering<br/>KMeans · Ward · HDBSCAN]
    F --> G
    G --> H[📝 Hebrew INSIGHTS.md<br/>🖼️ visual_clusters.html]
```

| Module | Responsibility |
|---|---|
| `config.py` | Loads the repository `.env`; every constant carries its unit (`slice_height_px`, `api_rate_limit_delay_seconds`, …) |
| `data_loader.py`, `site_filter.py` | Finds every site folder, enriches it with the Google rating (`targets.json`, then the folder's own `analysis.json`), and drops stores, portals and dead domains |
| `image_processor.py` | Overlapping slices of `mobile_full.png` (max 4), blurred layout wireframe, thumbnails |
| `vlm_client.py`, `holistic_analyzer.py` | One Gemini call per site (`gemini-3.6-flash`, JSON schema), at least 5 s apart; a 429 is retried with backoff, while a retired model (404), a rejected key or a used-up daily quota stops the run at once; results are cached per site, so a re-run resumes |
| `model_discovery.py` | `--check-model`: lists the models your key can use, keeps only the free-tier Flash family (never Pro/Ultra), and verifies one with a tiny structured multimodal call |
| `feature_builder.py`, `embedding_backend.py` | Normalized structural/UX/copy features plus visual embeddings (CLIP, with an offline fallback) |
| `clustering_engine.py` | Tries KMeans, Ward and HDBSCAN, scores them (silhouette, Calinski-Harabasz, size balance) and picks the best partition per vertical |
| `performance_analyzer.py`, `cluster_profiler.py`, `report_writer.py` | Weights sites by Google rating and reviews, names every archetype in Hebrew, writes the reports |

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
- For the visual stage only: **Python 3.10+** and a **Gemini API key** from [Google AI Studio](https://aistudio.google.com/) (the free tier is enough)

### Install

```bash
npm install
npm run install-browser        # same as: npx playwright install chromium
```

For the visual stage, create the Python environment once (PowerShell, from the repository root):

```powershell
py -3.10 -m venv visual_intelligence\.venv
visual_intelligence\.venv\Scripts\python.exe -m pip install -r visual_intelligence\requirements.txt
```

> [!TIP]
> If `pip` stops with `CERTIFICATE_VERIFY_FAILED` (an antivirus or proxy that re-signs HTTPS), install with a newer system pip, which uses the Windows certificate store: `python -m pip --python visual_intelligence\.venv\Scripts\python.exe install -r visual_intelligence\requirements.txt`.

The requirements include `sentence-transformers` (PyTorch, a few hundred MB). The CLIP model weights (about 600 MB) are downloaded once, on first use.

### Configure

There is **one `.env` for the whole repository**. The TypeScript scraper and the Python module both read it.

```bash
cp .env.example .env           # on Windows PowerShell: Copy-Item .env.example .env
```

Then open `.env` and set your keys:

```ini
GOOGLE_PLACES_API_KEY=your-key-here
GEMINI_API_KEY=your-gemini-key-here
```

| Variable | Required | Used by | Description |
|---|---|---|---|
| `GOOGLE_PLACES_API_KEY` | ✅ yes (for `collect` / `all`) | `src/collector.ts` | Places API (New) key. Sent as the `X-Goog-Api-Key` header. |
| `GEMINI_API_KEY` | ✅ yes (for `visual_intelligence`, unless `--skip-analysis`) | `visual_intelligence/` | Google AI Studio key for the Gemini API. |
| `ANTHROPIC_API_KEY` | ❌ optional | nothing yet | Reserved for future LLM-based analysis. The current code does not read it. |
| `SCRAPER_OUTPUT_DIR` | ❌ optional | `src/config.ts`, `visual_intelligence/` | Read and write the scraper output somewhere other than `output/` (useful for dry runs). Both stages honor it. |
| `GEMINI_MODEL_NAMES` | ❌ optional | `visual_intelligence/` | Comma-separated free-tier fallback chain (default `gemini-3.5-flash-lite, gemini-3.8-flash, gemini-3.6-flash, gemini-3.1-flash-lite, gemini-2.5-flash-lite, gemini-4-hydrogen`). A model answering 429/503 is skipped at once for that site; one that is retired, has no free quota or used its daily quota is dropped for the run; the batch stops only when all are exhausted. |
| `GEMINI_MODEL_NAME` | ❌ optional | `visual_intelligence/` | One preferred model tried before the default chain. Models get retired: if you see HTTP 404, run `--check-model`. |
| `VISUAL_INTELLIGENCE_RATE_LIMIT_DELAY_SECONDS` | ❌ optional | `visual_intelligence/` | Minimum seconds between two Gemini calls (default `5`, free-tier safe). |
| `VISUAL_INTELLIGENCE_HTTP_TIMEOUT_SECONDS` | ❌ optional | `visual_intelligence/` | Hard timeout of every Gemini call (default `45`); a timed-out call is retried once, three failed calls in a row stop the run. |
| `VISUAL_INTELLIGENCE_THINKING_LEVEL` | ❌ optional | `visual_intelligence/` | Gemini thinking level: `minimal` (default, fast and cheap), `low`, `medium`, `high`, or `default` (model's own setting). |
| `VISUAL_INTELLIGENCE_BLUEPRINT_TIMEOUT_SECONDS` | ❌ optional | `visual_intelligence/` | Hard timeout of the per-vertical blueprint call (default `90`). |
| `VISUAL_INTELLIGENCE_EMBEDDER` | ❌ optional | `visual_intelligence/` | `auto` (default: CLIP, falling back to image histograms if it cannot load), `clip` (CLIP or fail) or `histogram` (offline). |
| `VISUAL_INTELLIGENCE_RESULTS_DIRECTORY` | ❌ optional | `visual_intelligence/` | Where results and the cache go (default `visual_intelligence/results/`). |
| `VISUAL_INTELLIGENCE_EXCLUDED_DOMAINS_FILE` | ❌ optional | `visual_intelligence/` | Extra domains to exclude (default `visual_intelligence/excluded_domains.txt`). |

A variable that is already set in your shell wins over `.env`.

> [!WARNING]
> Never commit `.env`. The repository's `.gitignore` already excludes `.env` and `node_modules/`, and the Python module's virtual environment and `results/`.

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

### Visual intelligence (step 4)

Run it from the repository root, after the scraper has produced `output/`:

```powershell
visual_intelligence\.venv\Scripts\python.exe -m visual_intelligence
```

| Flag | Effect |
|---|---|
| `--limit-per-vertical-category N` | Analyze only the first `N` included site folders of each vertical: a cheap trial run. |
| `--vertical-category <name>` | Only one vertical (`emergency`, `appointments`, `portfolio`). |
| `--skip-analysis` | Never call Gemini: cluster and write the reports from the analyses already cached. |
| `--check-model` | Find a Gemini model that works for your key on the free tier (at most 3 tiny requests), print it, and exit. |
| `--embedder auto\|clip\|histogram` | Visual embeddings (default `auto`: CLIP, with a warning and an offline fallback if it cannot load). |
| `--excluded-domains-file <path>` | Extra domains to exclude, one per line (default `visual_intelligence/excluded_domains.txt`). |
| `--no-exclusions` | Analyze every folder, including stores, portals and dead domains. |
| `--targets-only` | Ignore folders that `targets.json` no longer lists. |
| `--output-directory <path>`, `--results-directory <path>` | Where to read the scraper output and where to write the results. |

By default **every site folder** under `output/` is analyzed, not only the ones in `targets.json`, so older folders still count. The Google rating comes from `targets.json`, then from the folder's own `analysis.json`; a site found in neither gets a neutral weight instead of being dropped.

A site is **excluded** from the analysis, and from the clusters, when it is:

- on the scraper's blacklist (`EXCLUDED_DOMAINS` in `src/config.ts`: stores, lead-generation portals, dead and blocked domains), so there is one list to maintain,
- listed in `visual_intelligence/excluded_domains.txt` (extra domains, one per line),
- in `excludedEcommerceSites` of `output/summary.json` (the stores the aggregator already filtered out), or
- an expired or parked domain (detected from the page title the scraper stored).

Every exclusion and its reason is written to `run_summary.json`.

> [!TIP]
> Gemini's free tier is the bottleneck: one call per site, at least 5 seconds apart, and no billing is needed (only Flash-family models are ever used, never Pro/Ultra). The run is **resumable**: finished sites are cached. A temporary 429 is retried with backoff (using the wait that Gemini suggests); a used-up daily quota, a retired model (404) or a rejected key stops the run immediately instead of looping through the remaining sites, and says what to do. The exit code is `2` for such an incomplete run.

```powershell
# Cheap trial: 3 sites per vertical (about 9 Gemini calls)
visual_intelligence\.venv\Scripts\python.exe -m visual_intelligence --limit-per-vertical-category 3

# One vertical only
visual_intelligence\.venv\Scripts\python.exe -m visual_intelligence --vertical-category emergency

# Re-cluster and rewrite the reports from the cache (no Gemini calls)
visual_intelligence\.venv\Scripts\python.exe -m visual_intelligence --skip-analysis

# Run the module's tests (offline: the real-output tests use a mocked Gemini)
visual_intelligence\.venv\Scripts\python.exe -m pytest visual_intelligence
```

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

The visual stage writes next to its code, in `visual_intelligence/results/`:

```text
visual_intelligence/results/
├── INSIGHTS_emergency.md          # Hebrew design & UX blueprint per vertical
├── INSIGHTS_appointments.md
├── INSIGHTS_portfolio.md
├── visual_clusters.html           # self-contained RTL board: archetypes, screenshots, filters
├── run_summary.json               # counts, failures, excluded sites with reasons, embedder used
├── emergency/
│   ├── cluster_assignments.json   # chosen algorithm, every evaluated candidate, site -> cluster
│   ├── example.co.il.analysis.json  # cached Gemini analysis (re-runs skip it)
│   └── clusters/                  # one self-contained folder per cluster (code-ready blueprints)
│       ├── index.json             # clusters, blueprint status, cache key
│       ├── synthesis_state.json   # cache: unchanged clusters -> 0 API calls
│       └── cluster_0/
│           ├── blueprint.json     # ClusterBlueprint: design tokens, sections, CTA, messaging, widgets
│           ├── facts.json         # exact Python statistics the blueprint is built from
│           └── members.json       # member sites with Google data and their full analysis
├── appointments/
├── portfolio/
└── logs/
    └── errors_2026-12-02.log      # MISSING_SCREENSHOT_ERROR, VLM_RATE_LIMIT_ERROR, … (ISO date)
```

**Blueprints (at most 3 extra calls per run, 0 when nothing changed):** after clustering, Python pre-aggregates exact per-cluster statistics (0 tokens); then ONE text-only structured call per vertical (all clusters together, through the same free-tier model chain) words the archetype names, the theme colors and the Hebrew copy templates. `blueprint.json` is an SDUI archetype preset for the Next.js generator's `SiteConfigSchema`: `theme_preset` (mode, six WCAG-checked hex colors, `fontFamily`, `borderRadius`), `features_preset`, `cta_preset` (`primaryAction` + 3-4 labels of at most 25 characters), an ordered `block_sequence` over the generator's 11 closed blocks (hero, services, pricing, trust_bar, gallery, before_after, reviews, faq, story, dynamic_form, contact; each with its variant, hero first and contact always last; `services` sections never become `pricing`) and `copywriting_templates` (badges, H1s, subheadlines with only `{rating}`, `{years}`, `{city}`, `{service}` placeholders). Block order, variants, the booking/lead/emergency flags and the CTA action are decided in Python from the cluster facts; `showBottomStickyBar`, `enableAccessibilityWidget` and `showExactAddress` are fixed defaults (onboarding turns the address off for a business without a storefront); phone numbers, addresses, names and CSS/accessibility rules never appear (the owner supplies the former during onboarding, React enforces the latter). Observed legacy traits stay in `facts.json`. Every number and enum in a blueprint comes from the Python facts, and each correction Python makes to the model's proposal is listed in `synthesis_warnings`. The result is cached by a hash of the vertical, the set of member domains per cluster (cluster numbering is ignored) and the blueprint prompt version. If the quota is exhausted the run still finishes: clusters and `facts.json` are kept, `blueprint.json` is simply missing and the next run retries. `--no-blueprints` skips the step.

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

### What the visual stage adds

Gemini looks at `mobile_fold.png`, `desktop_fold.png`, up to 4 overlapping slices of `mobile_full.png` and a blurred layout wireframe of each site, together with the scraper's text and DOM hints, and answers in a fixed JSON schema:

- **🎨 Visual design:** palette, dark vs light, typography hierarchy, whitespace, authenticity of the imagery (real field work, owner portrait, stock)
- **🎯 CTA architecture:** the exact Hebrew button copy, prominence, placement (hero, sticky bottom bar, floating, header, in a section), click friction, and mobile collisions such as an accessibility button on top of the WhatsApp button
- **✍️ Copy and messaging:** H1 clarity, value-proposition framing (urgency, craftsmanship, personal trust, price), pricing transparency, trust signals
- **📱 UX and responsiveness:** desktop-to-mobile adaptation, readability, navigation ergonomics, visible layout bugs
- **🧩 Page flow:** the exact top-to-bottom block order with each block's layout pattern, and visible widgets (booking calendar, price calculator, before/after slider)

Per vertical, the sites are then clustered into archetypes. Several algorithms are scored automatically (see the module table above), every archetype gets a Hebrew name and profile, and better-rated sites with more reviews count more in the statistics.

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

### Visual intelligence

- **`VLM_RATE_LIMIT_ERROR`:** the Gemini quota is used up (a per-minute 429 is retried automatically; a per-day one is not). The run stops cleanly, everything finished is cached, and the remaining sites are listed as pending in `run_summary.json`. Run the same command again later to resume.
- **`VLM_MODEL_UNAVAILABLE_ERROR` (HTTP 404, or 429 with `limit: 0`):** the model is retired or has no free-tier quota for your key. The run stops at the first site. Run `python -m visual_intelligence --check-model`, then set `GEMINI_MODEL_NAME` in `.env` to the model it verifies.
- **`VLM_AUTHENTICATION_ERROR` (HTTP 401/403):** the key in `GEMINI_API_KEY` was rejected. The run stops at once.
- **`CERTIFICATE_VERIFY_FAILED` on a Gemini call:** the module already uses the Windows certificate store (`truststore`), which fixes antivirus/proxy re-signed HTTPS; if you still see it, make sure `pip install -r visual_intelligence/requirements.txt` finished.
- **HTTP 503 "high demand":** temporary overload of a very new model; the call is retried. If it persists, pick another verified model with `--check-model`.
- **`MISSING_SCREENSHOT_ERROR`:** a site folder lacks one of the three PNGs. It is logged in `results/logs/errors_<date>.log` and skipped; the run continues. Re-scrape it with `npm run scrape -- --domain=<domain> --force`.
- **A warning that CLIP could not be loaded:** `auto` mode fell back to the offline histogram embedder, which separates sites less well. The first run needs a network connection to download the model; run with `--embedder clip` to make that a hard error instead of a fallback.
- **A store or dead site shows up in a cluster:** add its domain to `EXCLUDED_DOMAINS` in `src/config.ts` (the scraper's future collections skip it too) or to `visual_intelligence/excluded_domains.txt` (it only leaves the visual analysis), and run again. `run_summary.json` lists everything that was excluded, with the reason.
- **Re-analyze one site:** delete `visual_intelligence/results/<vertical>/<domain>.analysis.json` and run again. To re-analyze everything after a prompt change, bump `PROMPT_VERSION` in `visual_intelligence/config.py`.
- **Tall pages:** a page that needs more than 4 slices gets taller slices rather than losing its middle; very long pages are therefore read at lower detail.

### Heuristics need a human eye

Section labels, CTA kinds, and color groups are heuristics. Before drawing conclusions, open a few `mobile_fold.png` files next to their `analysis.json`.

> [!NOTE]
> The analysis is a snapshot of the homepage at scrape time. Sites change, so re-scrape with `--force` before publishing results.

---

## 📜 License

Private project. Not published under an open-source license.
