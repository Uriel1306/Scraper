# Israeli Local Service Websites — Benchmark Report

- **Generated:** 2026-12-01
- **Sites analyzed:** 58
- **Scrape status:** Completed: 58 · Failed:TIMEOUT_ERROR: 1 · Failed:UNKNOWN_ERROR: 1
- **Method:** Google Places (rating ≥ 4.5, ≥ 35 reviews) → Playwright mobile (390×844) DOM analysis + desktop (1440×900) capture.
- **Sampling:** each sub-niche is capped at its quota (best-rated sites first) so no profession dominates a category.
- **Excluded as stores:** none (Shopify or shopping-cart wording).

## Cross-category comparison

| Metric | emergency | appointments | portfolio |
|---|---|---|---|
| Sites analyzed | 19 | 19 | 20 |
| Click-to-Call above fold | 89.5% | 42.1% | 70% |
| WhatsApp above fold | 63.2% | 47.4% | 55% |
| Lead form above fold | 10.5% | 0% | 35% |
| H1 above fold | 89.5% | 52.6% | 85% |
| Hero media above fold | 73.7% | 78.9% | 100% |
| Floating WhatsApp button | 42.1% | 47.4% | 55% |
| Floating call button | 57.9% | 15.8% | 30% |
| Visible pricing | 36.8% | 31.6% | 40% |
| Booking widget | 0% | 0% | 0% |
| Map / Waze | 42.1% | 57.9% | 50% |
| Accessibility plugin | 78.9% | 57.9% | 65% |
| Accessibility statement link | 21.1% | 21.1% | 25% |
| FAQ | 57.9% | 10.5% | 45% |
| Schema markup (JSON-LD) | 84.2% | 73.7% | 85% |
| Section: ServicesPricing | 70.6% | 68.8% | 46.7% |
| Section: Gallery | 76.5% | 43.8% | 66.7% |
| Section: Reviews | 64.7% | 37.5% | 86.7% |
| Section: About | 35.3% | 25% | 13.3% |
| Section: Faq | 58.8% | 0% | 40% |
| Section: ServiceAreas | 35.3% | 0% | 46.7% |
| Section: ContactMap | 70.6% | 43.8% | 46.7% |
| Avg H1 length (chars) | 27.8 | 29 | 35.4 |
| Avg H2 length (chars) | 22.9 | 28.8 | 26.5 |
| Avg H1 font size (px, mobile) | 34.9 | 32.5 | 32.1 |
| Median sitemap pages | 71 | 50 | 107 |
| Top CMS | ElementorWordPress (52.6%) | Custom (52.6%) | ElementorWordPress (65%) |
| Top opening sequence | Hero → Gallery → Reviews → ServicesPricing | Hero → Reviews → Gallery → ServicesPricing | Hero → ContactMap → Reviews → Gallery |

## Emergency Services (חירום)

**Sites analyzed:** 19
**Sub-niches:** plumbers 3 · locksmiths 4 · ac-technicians 4 · electricians 4 · pest-control 4

### Above the fold (mobile 390×844)
| Click-to-Call | WhatsApp | Lead form | H1 | Hero media |
|---|---|---|---|---|
| 89.5% | 63.2% | 10.5% | 89.5% | 73.7% |

Floating WhatsApp: 42.1% · Floating call: 57.9%

### Top homepage section sequences
**Opening (first 4 sections):**
1. `Hero → Gallery → Reviews → ServicesPricing` — 2 (11.8%)
2. `Hero → About → Gallery → ContactMap` — 1 (5.9%)
3. `Hero → About → Gallery → ServicesPricing` — 1 (5.9%)

**Full page:**
1. `Hero → About → Gallery → ContactMap → Footer` — 1 (5.9%)
2. `Hero → About → Gallery → ServicesPricing → ContactMap` — 1 (5.9%)
3. `Hero → About → ServicesPricing → Reviews → ServiceAreas → Faq → ContactMap → Footer` — 1 (5.9%)

**Section presence (% of sites):** ServicesPricing 70.6% · Gallery 76.5% · Reviews 64.7% · About 35.3% · Faq 58.8% · ServiceAreas 35.3% · ContactMap 70.6%
_2 site(s) with fewer than 3 detected sections are left out of the section statistics (detection artifact)._

### Headings
- H1 length: avg **27.8**, min 9, max 64 (n=18)
- H2 length: avg **22.9**, min 4, max 62 (n=189)
- Avg H1 font size (mobile): 34.9px

### Top 10 CTA labels (% of sites)
1. חיוג (click-to-call) — 18 (94.7%)
2. WhatsApp — 14 (73.7%)
3. אימייל — 4 (21.1%)
4. הדברת נמלים — 3 (15.8%)
5. ניווט (Waze / Maps) — 3 (15.8%)
6. גבעתיים — 2 (10.5%)
7. הדברת דג הכסף — 2 (10.5%)
8. הדברת טרמיטים — 2 (10.5%)
9. הדברת יתושים — 2 (10.5%)
10. הדברת עכבישים — 2 (10.5%)

### Most common navigation pages (% of sites)
1. צור קשר — 14 (73.7%)
2. אודות — 12 (63.2%)
3. שירותים — 10 (52.6%)
4. אזורי שירות — 7 (36.8%)
5. בלוג — 7 (36.8%)
6. מחירון — 7 (36.8%)
7. המלצות — 5 (26.3%)
8. נגישות — 4 (21.1%)

### Feature adoption
| Pricing | Booking | Map/Waze | Accessibility plugin | Accessibility statement | FAQ | Schema |
|---|---|---|---|---|---|---|
| 36.8% | 0% | 42.1% | 78.9% | 21.1% | 57.9% | 84.2% |

- CMS / builder: ElementorWordPress 52.6%, Custom 26.3%, WordPress 21.1%
- Booking systems: —
- Accessibility widgets: OneClickAccessibility ×9, Ally ×2, GenericAccessibilityTrigger ×2, AccessiBe ×1, Enable ×1, NagishLi ×1, Sogo ×1, UserWay ×1

### Design tokens (similar colors grouped)
- Body backgrounds: `#ffffff` ×18, `#000000` ×1
- Primary CTA backgrounds: `#ffffff` ×3, `#008cd6` ×2, `#009900` ×2, `#fcb720` ×2, `#004aad` ×1, `#1f7a3a` ×1
- Primary text: `#333333` ×9, `#000000` ×5, `#666666` ×5
- Card surfaces: `#ffffff` ×8, `#0f1f63` ×2, `#202020` ×1, `#ba1d1f` ×1, `#e0e0e0` ×1
- Top fonts (system fallbacks excluded): Heebo (42.1%), Arial (26.3%), Open Sans Hebrew (21.1%), Rubik (15.8%), Assistant (10.5%)

---

## Appointments / Beauty (תורים)

**Sites analyzed:** 19
**Sub-niches:** barbers 5 · cosmeticians 5 · nail-technicians 5 · brow-artists 4

### Above the fold (mobile 390×844)
| Click-to-Call | WhatsApp | Lead form | H1 | Hero media |
|---|---|---|---|---|
| 42.1% | 47.4% | 0% | 52.6% | 78.9% |

Floating WhatsApp: 47.4% · Floating call: 15.8%

### Top homepage section sequences
**Opening (first 4 sections):**
1. `Hero → Reviews → Gallery → ServicesPricing` — 2 (12.5%)
2. `Hero → About → Reviews → ContactMap` — 1 (6.3%)
3. `Hero → ContactMap` — 1 (6.3%)

**Full page:**
1. `Hero → About → Reviews → ContactMap` — 1 (6.3%)
2. `Hero → ContactMap` — 1 (6.3%)
3. `Hero → ContactMap → Footer` — 1 (6.3%)

**Section presence (% of sites):** ServicesPricing 68.8% · Gallery 43.8% · Reviews 37.5% · About 25% · Faq 0% · ServiceAreas 0% · ContactMap 43.8%
_3 site(s) with fewer than 3 detected sections are left out of the section statistics (detection artifact)._

### Headings
- H1 length: avg **29**, min 11, max 54 (n=11)
- H2 length: avg **28.8**, min 3, max 480 (n=196)
- Avg H1 font size (mobile): 32.5px

### Top 10 CTA labels (% of sites)
1. חיוג (click-to-call) — 13 (68.4%)
2. WhatsApp — 10 (52.6%)
3. ניווט (Waze / Maps) — 6 (31.6%)
4. אימייל — 3 (15.8%)
5. הסרת שיער בלייזר — 2 (10.5%)
6. לכל המוצרים — 2 (10.5%)
7. פנים — 2 (10.5%)
8. [ קרא עוד ] — 1 (5.3%)
9. אביזרים — 1 (5.3%)
10. אדום קלאסי — 1 (5.3%)

### Most common navigation pages (% of sites)
1. אודות — 8 (42.1%)
2. בלוג — 6 (31.6%)
3. צור קשר — 5 (26.3%)
4. נגישות — 4 (21.1%)
5. שירותים — 3 (15.8%)
6. מחירון — 2 (10.5%)
7. גלריה — 1 (5.3%)
8. המלצות — 1 (5.3%)

### Feature adoption
| Pricing | Booking | Map/Waze | Accessibility plugin | Accessibility statement | FAQ | Schema |
|---|---|---|---|---|---|---|
| 31.6% | 0% | 57.9% | 57.9% | 21.1% | 10.5% | 73.7% |

- CMS / builder: Custom 52.6%, ElementorWordPress 42.1%, Wix 5.3%
- Booking systems: —
- Accessibility widgets: GenericAccessibilityTrigger ×6, OneClickAccessibility ×2, Ally ×1, Enable ×1, EqualWeb ×1, OneTap ×1

### Design tokens (similar colors grouped)
- Body backgrounds: `#ffffff` ×18, `#000000` ×1
- Primary CTA backgrounds: `#000000` ×3, `#1a73e8` ×2, `#957544` ×2, `#ebd0cd` ×2, `#1aa8ff` ×1, `#743f29` ×1
- Primary text: `#000000` ×10, `#333333` ×5, `#505050` ×2, `#ffffff` ×2
- Card surfaces: `#ffffff` ×9, `#111111` ×2, `#899c7f` ×1, `#f2dccf` ×1
- Top fonts (system fallbacks excluded): Roboto (26.3%), Assistant (21.1%), Heebo (21.1%), Rubik (21.1%), arial (10.5%)

---

## Portfolio / Home Improvement (תיק עבודות)

**Sites analyzed:** 20
**Sub-niches:** carpenters 5 · aluminum-pergolas 5 · cleaning-companies 5 · moving-companies 5

### Above the fold (mobile 390×844)
| Click-to-Call | WhatsApp | Lead form | H1 | Hero media |
|---|---|---|---|---|
| 70% | 55% | 35% | 85% | 100% |

Floating WhatsApp: 55% · Floating call: 30%

### Top homepage section sequences
**Opening (first 4 sections):**
1. `Hero → ContactMap → Reviews → Gallery` — 1 (6.7%)
2. `Hero → ContactMap → ServiceAreas → Gallery` — 1 (6.7%)
3. `Hero → ContactMap → ServicesPricing → ServiceAreas` — 1 (6.7%)

**Full page:**
1. `Hero → ContactMap → Reviews → Gallery → ContactMap → Footer` — 1 (6.7%)
2. `Hero → ContactMap → ServiceAreas → Gallery → Footer` — 1 (6.7%)
3. `Hero → ContactMap → ServicesPricing → ServiceAreas → ServicesPricing → Reviews → ContactMap → Footer` — 1 (6.7%)

**Section presence (% of sites):** ServicesPricing 46.7% · Gallery 66.7% · Reviews 86.7% · About 13.3% · Faq 40% · ServiceAreas 46.7% · ContactMap 46.7%
_5 site(s) with fewer than 3 detected sections are left out of the section statistics (detection artifact)._

### Headings
- H1 length: avg **35.4**, min 6, max 109 (n=19)
- H2 length: avg **26.5**, min 5, max 116 (n=212)
- Avg H1 font size (mobile): 32.1px

### Top 10 CTA labels (% of sites)
1. חיוג (click-to-call) — 16 (80%)
2. אימייל — 8 (40%)
3. ניווט (Waze / Maps) — 8 (40%)
4. WhatsApp — 7 (35%)
5. צור קשר — 3 (15%)
6. קרא עוד — 3 (15%)
7. קראו עוד — 2 (10%)
8. 💬 שאל את המוביל — 1 (5%)
9. 🧮 מחיר — 1 (5%)
10. אור יהודה — 1 (5%)

### Most common navigation pages (% of sites)
1. צור קשר — 16 (80%)
2. אודות — 14 (70%)
3. מחירון — 7 (35%)
4. שירותים — 7 (35%)
5. בלוג — 6 (30%)
6. גלריה — 6 (30%)
7. המלצות — 5 (25%)
8. נגישות — 5 (25%)

### Feature adoption
| Pricing | Booking | Map/Waze | Accessibility plugin | Accessibility statement | FAQ | Schema |
|---|---|---|---|---|---|---|
| 40% | 0% | 50% | 65% | 25% | 45% | 85% |

- CMS / builder: ElementorWordPress 65%, Custom 30%, WordPress 5%
- Booking systems: —
- Accessibility widgets: OneClickAccessibility ×6, GenericAccessibilityTrigger ×5, Ally ×2, Enable ×1, EqualWeb ×1, UserWay ×1, WpAccessibility ×1

### Design tokens (similar colors grouped)
- Body backgrounds: `#ffffff` ×19, `#0ab4ff` ×1
- Primary CTA backgrounds: `#ffffff` ×4, `#14243b` ×3, `#0e9dc7` ×2, `#000000` ×1, `#0f5fc2` ×1, `#25d366` ×1
- Primary text: `#000000` ×7, `#2c3e70` ×5, `#141d2d` ×4, `#7a7a7a` ×4
- Card surfaces: `#ffffff` ×10, `#000000` ×2, `#1abc9c` ×1, `#66c7f2` ×1
- Top fonts (system fallbacks excluded): Assistant (30%), Heebo (25%), Arial (15%), Rubik (15%), Open Sans (10%)
