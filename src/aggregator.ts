import { readFile, readdir, writeFile } from 'node:fs/promises';
import path from 'node:path';

import {
  ACCESSIBILITY_PANEL_CTA_TERMS,
  ACCESSIBILITY_TRIGGER_TERMS,
  ANALYSIS_FILE_NAME,
  CART_INDICATOR_TERMS,
  COLOR_GROUPING_MAX_DISTANCE,
  FORM_SUBMIT_TEXTS,
  MIN_CART_INDICATOR_COUNT,
  MIN_RELIABLE_SECTION_COUNT,
  NON_CONVERSION_CTA_TERMS,
  OUTPUT_DIR,
  REPORT_FILE_PATH,
  SCRAPE_LOG_FILE_PATH,
  SERVICE_OVERRIDE_TERMS,
  SOCIAL_HOST_FRAGMENTS,
  SUB_NICHE_DEFINITIONS,
  SUMMARY_FILE_PATH,
  SYSTEM_FONT_FAMILIES,
  TARGETS_FILE_PATH,
  TOP_COLOR_COUNT,
  TOP_CTA_TEXT_COUNT,
  TOP_FONT_COUNT,
  TOP_NAVIGATION_PAGE_COUNT,
  TOP_SECTION_SEQUENCE_COUNT,
  VERTICAL_CATEGORIES,
  isEntryModule,
  logError,
  logInfo,
  resolveSubNiche,
  toIsoDate,
} from './config.js';
import { ScrapeLogEntry, SiteAnalysis, TargetsFile, type CallToAction, type CtaKind, type VerticalCategory } from './schema.js';

// ---------------------------------------------------------------------------
// Summary types
// ---------------------------------------------------------------------------

interface RankedValue {
  value: string;
  count: number;
  sharePercent: number;
}

interface LengthStats {
  sampleCount: number;
  averageCharCount: number;
  minCharCount: number;
  maxCharCount: number;
}

interface SubNicheComposition {
  subNiche: string;
  availableCount: number;
  includedCount: number;
}

const REPORTED_SECTION_TYPES = ['ServicesPricing', 'Gallery', 'Reviews', 'About', 'Faq', 'ServiceAreas', 'ContactMap'] as const;

interface CategorySummary {
  category: VerticalCategory;
  siteCount: number;
  subNicheComposition: SubNicheComposition[];
  excludedForBalanceCount: number;
  unreliableSectionSiteCount: number;
  aboveFold: {
    clickToCallPercent: number;
    whatsappPercent: number;
    leadFormPercent: number;
    h1Percent: number;
    heroMediaPercent: number;
  };
  floating: {
    floatingWhatsappPercent: number;
    floatingClickToCallPercent: number;
  };
  topSectionSequences: RankedValue[];
  topOpeningSequences: RankedValue[];
  sectionPresencePercent: Record<string, number>;
  h1Length: LengthStats;
  h2Length: LengthStats;
  averageH1FontSizePx: number | null;
  topCtaTexts: RankedValue[];
  topNavigationPages: RankedValue[];
  averageSitemapPageCount: number | null;
  medianSitemapPageCount: number | null;
  featureAdoption: {
    visiblePricingPercent: number;
    bookingWidgetPercent: number;
    mapOrWazePercent: number;
    accessibilityWidgetPercent: number;
    accessibilityStatementPercent: number;
    faqPercent: number;
    schemaMarkupPercent: number;
  };
  cmsPlatforms: RankedValue[];
  bookingSystems: RankedValue[];
  accessibilityWidgets: RankedValue[];
  palette: {
    bodyBackgroundColors: RankedValue[];
    primaryCtaBackgroundColors: RankedValue[];
    primaryTextColors: RankedValue[];
    cardSurfaceColors: RankedValue[];
  };
  topFonts: RankedValue[];
}

interface BenchmarkSummary {
  generatedAt: string;
  siteCount: number;
  isBalancedBySubNiche: boolean;
  /** Scraped sites left out as stores (Shopify / shopping-cart wording), as `category/domain`. */
  excludedEcommerceSites: string[];
  scrapeStatusCounts: Record<string, number>;
  categories: CategorySummary[];
}

// ---------------------------------------------------------------------------
// Statistics helpers
// ---------------------------------------------------------------------------

function toPercent(matchingCount: number, totalCount: number): number {
  return totalCount === 0 ? 0 : Math.round((matchingCount / totalCount) * 1000) / 10;
}

function percentOf(analyses: SiteAnalysis[], predicate: (analysis: SiteAnalysis) => boolean): number {
  return toPercent(analyses.filter(predicate).length, analyses.length);
}

/** `shareDenominator` lets callers express share-of-sites rather than share-of-occurrences. */
function rankValues(values: string[], topCount: number, shareDenominator = values.length): RankedValue[] {
  const countByValue = new Map<string, number>();
  for (const value of values) countByValue.set(value, (countByValue.get(value) ?? 0) + 1);
  return [...countByValue.entries()]
    .sort((first, second) => second[1] - first[1] || first[0].localeCompare(second[0]))
    .slice(0, topCount)
    .map(([value, count]) => ({ value, count, sharePercent: toPercent(count, shareDenominator) }));
}

function computeLengthStats(texts: string[]): LengthStats {
  if (texts.length === 0) return { sampleCount: 0, averageCharCount: 0, minCharCount: 0, maxCharCount: 0 };
  const charCounts = texts.map((text) => [...text].length);
  const totalCharCount = charCounts.reduce((sum, charCount) => sum + charCount, 0);
  return {
    sampleCount: texts.length,
    averageCharCount: Math.round((totalCharCount / texts.length) * 10) / 10,
    minCharCount: Math.min(...charCounts),
    maxCharCount: Math.max(...charCounts),
  };
}

function averageOf(numbers: number[]): number | null {
  if (numbers.length === 0) return null;
  return Math.round((numbers.reduce((sum, value) => sum + value, 0) / numbers.length) * 10) / 10;
}

/** The median is robust against a single huge catalog/e-commerce sitemap. */
function medianOf(numbers: number[]): number | null {
  if (numbers.length === 0) return null;
  const sortedNumbers = [...numbers].sort((first, second) => first - second);
  const middleIndex = Math.floor(sortedNumbers.length / 2);
  const lowerMiddle = sortedNumbers[middleIndex - 1] ?? 0;
  const upperMiddle = sortedNumbers[middleIndex] ?? 0;
  return sortedNumbers.length % 2 === 0 ? Math.round(((lowerMiddle + upperMiddle) / 2) * 10) / 10 : upperMiddle;
}

// ---------------------------------------------------------------------------
// Color grouping
// ---------------------------------------------------------------------------

interface RgbColor {
  red: number;
  green: number;
  blue: number;
}

function parseHexColor(hexColor: string): RgbColor | null {
  const match = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hexColor);
  if (!match) return null;
  return { red: parseInt(match[1] ?? '0', 16), green: parseInt(match[2] ?? '0', 16), blue: parseInt(match[3] ?? '0', 16) };
}

function computeColorDistance(first: RgbColor, second: RgbColor): number {
  return Math.sqrt((first.red - second.red) ** 2 + (first.green - second.green) ** 2 + (first.blue - second.blue) ** 2);
}

/**
 * Groups near-identical colors (#fefdfb ≈ #ffffff) so that the palette ranking is not split into one-off hex values.
 * The most frequent member is shown as the group's representative.
 */
function groupSimilarColors(hexColors: string[], topCount: number, shareDenominator: number): RankedValue[] {
  const countByColor = new Map<string, number>();
  for (const hexColor of hexColors) countByColor.set(hexColor.toLowerCase(), (countByColor.get(hexColor.toLowerCase()) ?? 0) + 1);
  const colorsByFrequency = [...countByColor.entries()].sort((first, second) => second[1] - first[1] || first[0].localeCompare(second[0]));

  const groups: { representative: string; representativeRgb: RgbColor | null; count: number }[] = [];
  for (const [hexColor, count] of colorsByFrequency) {
    const rgbColor = parseHexColor(hexColor);
    const matchingGroup = groups.find(
      (group) => rgbColor !== null && group.representativeRgb !== null && computeColorDistance(rgbColor, group.representativeRgb) <= COLOR_GROUPING_MAX_DISTANCE,
    );
    if (matchingGroup) matchingGroup.count += count;
    else groups.push({ representative: hexColor, representativeRgb: rgbColor, count });
  }
  return groups
    .sort((first, second) => second.count - first.count || first.representative.localeCompare(second.representative))
    .slice(0, topCount)
    .map((group) => ({ value: group.representative, count: group.count, sharePercent: toPercent(group.count, shareDenominator) }));
}

// ---------------------------------------------------------------------------
// CTA / section / floating helpers
// ---------------------------------------------------------------------------

const HEBREW_LETTER_PATTERN = /[֐-׿]/;
const SEQUENCE_SEPARATOR = ' → ';
const OPENING_SEQUENCE_SECTION_COUNT = 4;
const CTA_KIND_LABELS: Partial<Record<CtaKind, string>> = {
  ClickToCall: 'חיוג (click-to-call)',
  Whatsapp: 'WhatsApp',
  Email: 'אימייל',
  Navigation: 'ניווט (Waze / Maps)',
};

function toSectionSequence(analysis: SiteAnalysis, maxSectionCount = Infinity): string {
  const sectionTypes = analysis.sections
    .map((section) => section.sectionType)
    .filter((sectionType) => sectionType !== 'Unknown')
    .filter((sectionType, index, all) => index === 0 || all[index - 1] !== sectionType);
  return sectionTypes.slice(0, maxSectionCount).join(SEQUENCE_SEPARATOR) || '(undetected)';
}

/** Section detection that found fewer than the minimum number of sections is a scraping artifact, not a page design. */
function hasReliableSections(analysis: SiteAnalysis): boolean {
  return analysis.sections.length >= MIN_RELIABLE_SECTION_COUNT;
}

/** analysis.json files written before `ctaKind` existed default to Generic: recover the kind from the link. */
function resolveCtaKind(cta: CallToAction): CtaKind {
  if (cta.ctaKind !== 'Generic') return cta.ctaKind;
  const href = (cta.href ?? '').toLowerCase();
  if (href.startsWith('tel:')) return 'ClickToCall';
  if (/wa\.me|whatsapp/.test(href)) return 'Whatsapp';
  if (href.startsWith('mailto:')) return 'Email';
  if (/waze\.com|maps\.google|goo\.gl\/maps|maps\.app\.goo\.gl/.test(href)) return 'Navigation';
  return 'Generic';
}

/** Same noise rules as the scraper, so that analysis.json files from older runs are cleaned at report time too. */
function isAccessibilityPanelCta(cta: CallToAction): boolean {
  return ACCESSIBILITY_PANEL_CTA_TERMS.some((term) => cta.text.includes(term));
}

function isNoiseCta(cta: CallToAction): boolean {
  if (isAccessibilityPanelCta(cta)) return true;
  const normalizedText = cta.text.toLowerCase();
  const href = (cta.href ?? '').toLowerCase();
  if (SOCIAL_HOST_FRAGMENTS.some((fragment) => href.includes(fragment))) return true;
  if (ACCESSIBILITY_TRIGGER_TERMS.some((term) => normalizedText.includes(term.toLowerCase()))) return true;
  if (NON_CONVERSION_CTA_TERMS.some((term) => normalizedText === term.toLowerCase() || (term.length >= 6 && normalizedText.includes(term.toLowerCase())))) return true;
  if (FORM_SUBMIT_TEXTS.some((submitText) => normalizedText === submitText.toLowerCase())) return true;
  if (/\?$/.test(cta.text)) return true; // FAQ accordion triggers
  if (/\d.*(ביקורות|ביקורת|reviews)|^★|^⭐/i.test(cta.text)) return true; // rating badges
  return false;
}

/** Stable label for ranking: contact CTAs share one label regardless of the phone number in their text. */
function toCtaLabel(cta: CallToAction): string | null {
  if (isNoiseCta(cta)) return null;
  const kindLabel = CTA_KIND_LABELS[resolveCtaKind(cta)];
  if (kindLabel) return kindLabel;
  const cleanedText = cta.text.replace(/^[\s‹›«»←→↩↪▸▶>★⭐]+|[\s‹›«»←→↩↪▸▶>]+$/g, '').trim();
  if (!HEBREW_LETTER_PATTERN.test(cleanedText) || /@|\d{2,3}-?\d{6,7}/.test(cleanedText)) return null;
  return cleanedText;
}

/** A floating call/WhatsApp *button*: sticky top bars (site headers that merely contain a link) do not count. */
function hasFloatingContactButton(analysis: SiteAnalysis, kind: 'whatsapp' | 'call'): boolean {
  return analysis.floatingElements.some(
    (element) => element.pinnedEdge !== 'top' && (kind === 'whatsapp' ? element.isWhatsapp : element.isClickToCall),
  );
}

/** Counts each value at most once per site — "% of sites that ..." semantics. */
function collectPerSiteValues(analyses: SiteAnalysis[], extractValues: (analysis: SiteAnalysis) => string[]): string[] {
  return analyses.flatMap((analysis) => [...new Set(extractValues(analysis))]);
}

function hasMapOrWaze(analysis: SiteAnalysis): boolean {
  return analysis.features.hasMapEmbed || analysis.contacts.navigationLinks.length > 0;
}

function isSystemFont(fontFamily: string): boolean {
  return SYSTEM_FONT_FAMILIES.includes(fontFamily.toLowerCase());
}

// ---------------------------------------------------------------------------
// Sample selection
// ---------------------------------------------------------------------------

function computeQualityScore(analysis: SiteAnalysis): number {
  return analysis.target.rating * Math.log10(analysis.target.userRatingCount + 1);
}

function resolveAnalysisSubNiche(analysis: SiteAnalysis): string {
  return analysis.target.subNiche ?? resolveSubNiche(analysis.target.category, analysis.target.searchQuery) ?? 'unclassified';
}

/**
 * Caps every sub-niche at its quota (best-rated first) so that one profession cannot dominate a category's statistics.
 * Nothing is deleted from disk: surplus sites are only left out of the aggregates.
 */
function selectBalancedSample(
  categoryAnalyses: SiteAnalysis[],
  category: VerticalCategory,
  isBalancedBySubNiche: boolean,
): { selectedAnalyses: SiteAnalysis[]; subNicheComposition: SubNicheComposition[] } {
  const analysesBySubNiche = new Map<string, SiteAnalysis[]>();
  for (const analysis of categoryAnalyses) {
    const subNiche = resolveAnalysisSubNiche(analysis);
    analysesBySubNiche.set(subNiche, [...(analysesBySubNiche.get(subNiche) ?? []), analysis]);
  }

  const selectedAnalyses: SiteAnalysis[] = [];
  const subNicheComposition: SubNicheComposition[] = [];
  for (const [subNiche, subNicheAnalyses] of analysesBySubNiche) {
    const quota = SUB_NICHE_DEFINITIONS[category].find((definition) => definition.subNiche === subNiche)?.targetCount;
    const rankedAnalyses = [...subNicheAnalyses].sort((first, second) => computeQualityScore(second) - computeQualityScore(first));
    const includedAnalyses = isBalancedBySubNiche && quota !== undefined ? rankedAnalyses.slice(0, quota) : rankedAnalyses;
    selectedAnalyses.push(...includedAnalyses);
    subNicheComposition.push({ subNiche, availableCount: subNicheAnalyses.length, includedCount: includedAnalyses.length });
  }
  const definitionOrder = SUB_NICHE_DEFINITIONS[category].map((definition) => definition.subNiche as string);
  subNicheComposition.sort((first, second) => {
    const firstIndex = definitionOrder.indexOf(first.subNiche);
    const secondIndex = definitionOrder.indexOf(second.subNiche);
    return (firstIndex === -1 ? 99 : firstIndex) - (secondIndex === -1 ? 99 : secondIndex);
  });
  return { selectedAnalyses, subNicheComposition };
}

// ---------------------------------------------------------------------------
// Aggregation
// ---------------------------------------------------------------------------

function summarizeCategory(
  category: VerticalCategory,
  availableAnalyses: SiteAnalysis[],
  isBalancedBySubNiche: boolean,
): CategorySummary {
  const { selectedAnalyses: analyses, subNicheComposition } = selectBalancedSample(availableAnalyses, category, isBalancedBySubNiche);
  const siteCount = analyses.length;
  const nonNull = <T>(value: T | null): value is T => value !== null;
  const analysesWithReliableSections = analyses.filter(hasReliableSections);

  return {
    category,
    siteCount,
    subNicheComposition,
    excludedForBalanceCount: availableAnalyses.length - siteCount,
    unreliableSectionSiteCount: siteCount - analysesWithReliableSections.length,
    aboveFold: {
      clickToCallPercent: percentOf(analyses, (analysis) => analysis.aboveFold.hasClickToCallAboveFold),
      whatsappPercent: percentOf(analyses, (analysis) => analysis.aboveFold.hasWhatsappAboveFold),
      leadFormPercent: percentOf(analyses, (analysis) => analysis.aboveFold.hasLeadFormAboveFold),
      h1Percent: percentOf(analyses, (analysis) => analysis.aboveFold.hasH1AboveFold),
      heroMediaPercent: percentOf(analyses, (analysis) => analysis.aboveFold.hasHeroMediaAboveFold),
    },
    floating: {
      floatingWhatsappPercent: percentOf(analyses, (analysis) => hasFloatingContactButton(analysis, 'whatsapp')),
      floatingClickToCallPercent: percentOf(analyses, (analysis) => hasFloatingContactButton(analysis, 'call')),
    },
    topSectionSequences: rankValues(analysesWithReliableSections.map((analysis) => toSectionSequence(analysis)), TOP_SECTION_SEQUENCE_COUNT),
    topOpeningSequences: rankValues(
      analysesWithReliableSections.map((analysis) => toSectionSequence(analysis, OPENING_SEQUENCE_SECTION_COUNT)),
      TOP_SECTION_SEQUENCE_COUNT,
    ),
    sectionPresencePercent: Object.fromEntries(
      REPORTED_SECTION_TYPES.map((sectionType) => [
        sectionType,
        percentOf(analysesWithReliableSections, (analysis) => analysis.sections.some((section) => section.sectionType === sectionType)),
      ]),
    ),
    h1Length: computeLengthStats(analyses.map((analysis) => analysis.seo.h1?.text ?? '').filter(Boolean)),
    h2Length: computeLengthStats(analyses.flatMap((analysis) => analysis.seo.h2Texts)),
    averageH1FontSizePx: averageOf(analyses.map((analysis) => analysis.seo.h1?.fontSizePx ?? null).filter(nonNull)),
    topCtaTexts: rankValues(
      collectPerSiteValues(analyses, (analysis) => analysis.callsToAction.map(toCtaLabel).filter(nonNull)),
      TOP_CTA_TEXT_COUNT,
      siteCount,
    ),
    topNavigationPages: rankValues(
      collectPerSiteValues(analyses, (analysis) => analysis.navigation.pageCategories),
      TOP_NAVIGATION_PAGE_COUNT,
      siteCount,
    ),
    averageSitemapPageCount: averageOf(
      analyses.filter((analysis) => analysis.sitemap.isAvailable).map((analysis) => analysis.sitemap.pageCount),
    ),
    medianSitemapPageCount: medianOf(
      analyses.filter((analysis) => analysis.sitemap.isAvailable).map((analysis) => analysis.sitemap.pageCount),
    ),
    featureAdoption: {
      visiblePricingPercent: percentOf(analyses, (analysis) => analysis.features.hasVisiblePricing),
      bookingWidgetPercent: percentOf(analyses, (analysis) => analysis.features.bookingSystems.length > 0),
      mapOrWazePercent: percentOf(analyses, hasMapOrWaze),
      accessibilityWidgetPercent: percentOf(analyses, (analysis) => analysis.features.accessibilityWidgets.length > 0),
      accessibilityStatementPercent: percentOf(analyses, (analysis) => analysis.navigation.pageCategories.includes('נגישות')),
      faqPercent: percentOf(analyses, (analysis) => analysis.features.hasFaq),
      schemaMarkupPercent: percentOf(analyses, (analysis) => analysis.seo.hasSchemaMarkup),
    },
    cmsPlatforms: rankValues(analyses.map((analysis) => analysis.features.cmsPlatform), 10, siteCount),
    bookingSystems: rankValues(collectPerSiteValues(analyses, (analysis) => analysis.features.bookingSystems), 10, siteCount),
    accessibilityWidgets: rankValues(
      collectPerSiteValues(analyses, (analysis) => analysis.features.accessibilityWidgets),
      10,
      siteCount,
    ),
    palette: {
      bodyBackgroundColors: groupSimilarColors(analyses.map((analysis) => analysis.designTokens.bodyBackgroundColor).filter(nonNull), TOP_COLOR_COUNT, siteCount),
      primaryCtaBackgroundColors: groupSimilarColors(analyses.map((analysis) => analysis.designTokens.primaryCtaBackgroundColor).filter(nonNull), TOP_COLOR_COUNT, siteCount),
      primaryTextColors: groupSimilarColors(analyses.map((analysis) => analysis.designTokens.primaryTextColor).filter(nonNull), TOP_COLOR_COUNT, siteCount),
      cardSurfaceColors: groupSimilarColors(analyses.map((analysis) => analysis.designTokens.cardSurfaceColor).filter(nonNull), TOP_COLOR_COUNT, siteCount),
    },
    topFonts: rankValues(
      collectPerSiteValues(analyses, (analysis) => analysis.designTokens.fontFamilies.filter((fontFamily) => !isSystemFont(fontFamily))),
      TOP_FONT_COUNT,
      siteCount,
    ),
  };
}

// ---------------------------------------------------------------------------
// Input
// ---------------------------------------------------------------------------

async function readScrapeLog(): Promise<ScrapeLogEntry[]> {
  try {
    return ScrapeLogEntry.array().parse(JSON.parse(await readFile(SCRAPE_LOG_FILE_PATH, 'utf8')));
  } catch {
    return [];
  }
}

async function readTargetDomains(): Promise<Set<string> | null> {
  try {
    const targetsFile = TargetsFile.parse(JSON.parse(await readFile(TARGETS_FILE_PATH, 'utf8')));
    return new Set(targetsFile.targets.map((target) => target.normalizedDomain));
  } catch {
    return null;
  }
}

/** Shopping-cart wording found in CTAs, floating elements or navigation links. */
function findCartIndicators(analysis: SiteAnalysis): string[] {
  const visibleTexts = [
    ...analysis.callsToAction.map((cta) => cta.text),
    ...analysis.floatingElements.map((element) => element.description),
    ...analysis.navigation.internalLinks.map((link) => link.text),
  ];
  return CART_INDICATOR_TERMS.filter((term) => visibleTexts.some((text) => text.includes(term)));
}

/** Strong service intent (booking / quote wording) in headings, CTAs, navigation or floating elements. */
function showsServiceIntent(analysis: SiteAnalysis): boolean {
  if (analysis.callsToAction.some((cta) => cta.ctaKind === 'Booking' || cta.ctaKind === 'Quote')) return true;
  const visibleTexts = [
    ...(analysis.seo.h1 ? [analysis.seo.h1.text] : []),
    ...analysis.seo.h2Texts,
    ...analysis.seo.h3Texts,
    ...analysis.callsToAction.map((cta) => cta.text),
    ...analysis.floatingElements.map((element) => element.description),
    ...analysis.navigation.internalLinks.map((link) => link.text),
  ];
  return SERVICE_OVERRIDE_TERMS.some((term) => visibleTexts.some((text) => text.includes(term)));
}

/**
 * Stores are not local service businesses: Shopify sites, or sites showing shopping-cart wording
 * (at least MIN_CART_INDICATOR_COUNT distinct phrases). A site with strong service intent is never excluded.
 */
function isEcommerceSite(analysis: SiteAnalysis): boolean {
  if (showsServiceIntent(analysis)) return false;
  return analysis.features.cmsPlatform === 'Shopify' || findCartIndicators(analysis).length >= MIN_CART_INDICATOR_COUNT;
}

interface SiteAnalysisSelection {
  siteAnalyses: SiteAnalysis[];
  /** Scraped sites left out because they are stores, as `category/domain`. */
  excludedEcommerceSites: string[];
}

/**
 * Reads every analysis.json that belongs to a current target and whose latest scrape did not fail
 * (a timed-out scrape could leave a stale file behind in older runs). E-commerce sites are filtered out.
 */
async function readSiteAnalyses(scrapeLogEntries: ScrapeLogEntry[]): Promise<SiteAnalysisSelection> {
  const excludedEcommerceSites: string[] = [];
  const failedDomains = new Set(scrapeLogEntries.filter((entry) => entry.status === 'Failed').map((entry) => entry.normalizedDomain));
  const targetDomains = await readTargetDomains();
  const siteAnalyses: SiteAnalysis[] = [];
  for (const category of VERTICAL_CATEGORIES) {
    const categoryDir = path.join(OUTPUT_DIR, category);
    const domainDirNames = await readdir(categoryDir).catch(() => [] as string[]);
    for (const domainDirName of domainDirNames) {
      const analysisPath = path.join(categoryDir, domainDirName, ANALYSIS_FILE_NAME);
      try {
        const parseResult = SiteAnalysis.safeParse(JSON.parse(await readFile(analysisPath, 'utf8')));
        if (!parseResult.success) {
          logError(`VALIDATION_ERROR: skipping ${analysisPath}`);
          continue;
        }
        const normalizedDomain = parseResult.data.target.normalizedDomain;
        if (failedDomains.has(normalizedDomain)) continue;
        if (targetDomains && !targetDomains.has(normalizedDomain)) continue;
        if (isEcommerceSite(parseResult.data)) {
          excludedEcommerceSites.push(`${category}/${normalizedDomain}`);
          continue;
        }
        siteAnalyses.push(parseResult.data);
      } catch {
        // directory without analysis.json (failed scrape) — skip silently
      }
    }
  }
  return { siteAnalyses, excludedEcommerceSites };
}

function summarizeScrapeStatuses(scrapeLogEntries: ScrapeLogEntry[]): Record<string, number> {
  const statusCounts: Record<string, number> = {};
  for (const entry of scrapeLogEntries) {
    const statusKey = entry.errorCode ? `${entry.status}:${entry.errorCode}` : entry.status;
    statusCounts[statusKey] = (statusCounts[statusKey] ?? 0) + 1;
  }
  return statusCounts;
}

// ---------------------------------------------------------------------------
// Markdown rendering
// ---------------------------------------------------------------------------

const CATEGORY_LABELS: Record<VerticalCategory, string> = {
  emergency: 'Emergency Services (חירום)',
  appointments: 'Appointments / Beauty (תורים)',
  portfolio: 'Portfolio / Home Improvement (תיק עבודות)',
};

function escapeTableCell(value: string): string {
  return value.replace(/\|/g, '\\|').replace(/\n/g, ' ');
}

function renderRankedList(rankedValues: RankedValue[], formatValue: (value: string) => string = (value) => value): string {
  if (rankedValues.length === 0) return '_No data_';
  return rankedValues
    .map((rankedValue, index) => `${index + 1}. ${formatValue(rankedValue.value)} — ${rankedValue.count} (${rankedValue.sharePercent}%)`)
    .join('\n');
}

function renderColorList(rankedValues: RankedValue[]): string {
  if (rankedValues.length === 0) return '_No data_';
  return rankedValues.map((rankedValue) => `\`${rankedValue.value}\` ×${rankedValue.count}`).join(', ');
}

function renderSubNicheComposition(composition: SubNicheComposition[]): string {
  return composition
    .map((entry) =>
      entry.availableCount === entry.includedCount
        ? `${entry.subNiche} ${entry.includedCount}`
        : `${entry.subNiche} ${entry.includedCount} (of ${entry.availableCount})`,
    )
    .join(' · ');
}

function renderComparisonTable(categorySummaries: CategorySummary[]): string {
  const formatPercent = (value: number): string => `${value}%`;
  const rows: Array<[string, (summary: CategorySummary) => string]> = [
    ['Sites analyzed', (summary) => String(summary.siteCount)],
    ['Click-to-Call above fold', (summary) => formatPercent(summary.aboveFold.clickToCallPercent)],
    ['WhatsApp above fold', (summary) => formatPercent(summary.aboveFold.whatsappPercent)],
    ['Lead form above fold', (summary) => formatPercent(summary.aboveFold.leadFormPercent)],
    ['H1 above fold', (summary) => formatPercent(summary.aboveFold.h1Percent)],
    ['Hero media above fold', (summary) => formatPercent(summary.aboveFold.heroMediaPercent)],
    ['Floating WhatsApp button', (summary) => formatPercent(summary.floating.floatingWhatsappPercent)],
    ['Floating call button', (summary) => formatPercent(summary.floating.floatingClickToCallPercent)],
    ['Visible pricing', (summary) => formatPercent(summary.featureAdoption.visiblePricingPercent)],
    ['Booking widget', (summary) => formatPercent(summary.featureAdoption.bookingWidgetPercent)],
    ['Map / Waze', (summary) => formatPercent(summary.featureAdoption.mapOrWazePercent)],
    ['Accessibility plugin', (summary) => formatPercent(summary.featureAdoption.accessibilityWidgetPercent)],
    ['Accessibility statement link', (summary) => formatPercent(summary.featureAdoption.accessibilityStatementPercent)],
    ['FAQ', (summary) => formatPercent(summary.featureAdoption.faqPercent)],
    ['Schema markup (JSON-LD)', (summary) => formatPercent(summary.featureAdoption.schemaMarkupPercent)],
    ...REPORTED_SECTION_TYPES.map((sectionType): [string, (summary: CategorySummary) => string] => [
      `Section: ${sectionType}`,
      (summary) => formatPercent(summary.sectionPresencePercent[sectionType] ?? 0),
    ]),
    ['Avg H1 length (chars)', (summary) => String(summary.h1Length.averageCharCount)],
    ['Avg H2 length (chars)', (summary) => String(summary.h2Length.averageCharCount)],
    ['Avg H1 font size (px, mobile)', (summary) => String(summary.averageH1FontSizePx ?? '—')],
    ['Median sitemap pages', (summary) => String(summary.medianSitemapPageCount ?? '—')],
    ['Top CMS', (summary) => summary.cmsPlatforms[0] ? `${summary.cmsPlatforms[0].value} (${summary.cmsPlatforms[0].sharePercent}%)` : '—'],
    ['Top opening sequence', (summary) => summary.topOpeningSequences[0]?.value ?? '—'],
  ];
  const headerRow = `| Metric | ${categorySummaries.map((summary) => summary.category).join(' | ')} |`;
  const separatorRow = `|---|${categorySummaries.map(() => '---').join('|')}|`;
  const bodyRows = rows.map(
    ([label, formatCell]) => `| ${label} | ${categorySummaries.map((summary) => escapeTableCell(formatCell(summary))).join(' | ')} |`,
  );
  return [headerRow, separatorRow, ...bodyRows].join('\n');
}

function renderCategorySection(summary: CategorySummary): string {
  const formatLengthStats = (stats: LengthStats): string =>
    `avg **${stats.averageCharCount}**, min ${stats.minCharCount}, max ${stats.maxCharCount} (n=${stats.sampleCount})`;
  const presenceLine = REPORTED_SECTION_TYPES.map((sectionType) => `${sectionType} ${summary.sectionPresencePercent[sectionType] ?? 0}%`).join(' · ');
  const reliabilityNote =
    summary.unreliableSectionSiteCount > 0
      ? `\n_${summary.unreliableSectionSiteCount} site(s) with fewer than ${MIN_RELIABLE_SECTION_COUNT} detected sections are left out of the section statistics (detection artifact)._`
      : '';
  return `## ${CATEGORY_LABELS[summary.category]}

**Sites analyzed:** ${summary.siteCount}${summary.excludedForBalanceCount > 0 ? ` (${summary.excludedForBalanceCount} extra site(s) left out to balance sub-niches)` : ''}
**Sub-niches:** ${renderSubNicheComposition(summary.subNicheComposition)}

### Above the fold (mobile 390×844)
| Click-to-Call | WhatsApp | Lead form | H1 | Hero media |
|---|---|---|---|---|
| ${summary.aboveFold.clickToCallPercent}% | ${summary.aboveFold.whatsappPercent}% | ${summary.aboveFold.leadFormPercent}% | ${summary.aboveFold.h1Percent}% | ${summary.aboveFold.heroMediaPercent}% |

Floating WhatsApp: ${summary.floating.floatingWhatsappPercent}% · Floating call: ${summary.floating.floatingClickToCallPercent}%

### Top homepage section sequences
**Opening (first ${OPENING_SEQUENCE_SECTION_COUNT} sections):**
${renderRankedList(summary.topOpeningSequences, (value) => `\`${value}\``)}

**Full page:**
${renderRankedList(summary.topSectionSequences, (value) => `\`${value}\``)}

**Section presence (% of sites):** ${presenceLine}${reliabilityNote}

### Headings
- H1 length: ${formatLengthStats(summary.h1Length)}
- H2 length: ${formatLengthStats(summary.h2Length)}
- Avg H1 font size (mobile): ${summary.averageH1FontSizePx ?? '—'}px

### Top ${TOP_CTA_TEXT_COUNT} CTA labels (% of sites)
${renderRankedList(summary.topCtaTexts)}

### Most common navigation pages (% of sites)
${renderRankedList(summary.topNavigationPages)}

### Feature adoption
| Pricing | Booking | Map/Waze | Accessibility plugin | Accessibility statement | FAQ | Schema |
|---|---|---|---|---|---|---|
| ${summary.featureAdoption.visiblePricingPercent}% | ${summary.featureAdoption.bookingWidgetPercent}% | ${summary.featureAdoption.mapOrWazePercent}% | ${summary.featureAdoption.accessibilityWidgetPercent}% | ${summary.featureAdoption.accessibilityStatementPercent}% | ${summary.featureAdoption.faqPercent}% | ${summary.featureAdoption.schemaMarkupPercent}% |

- CMS / builder: ${summary.cmsPlatforms.map((item) => `${item.value} ${item.sharePercent}%`).join(', ') || '—'}
- Booking systems: ${summary.bookingSystems.map((item) => `${item.value} ×${item.count}`).join(', ') || '—'}
- Accessibility widgets: ${summary.accessibilityWidgets.map((item) => `${item.value} ×${item.count}`).join(', ') || '—'}

### Design tokens (similar colors grouped)
- Body backgrounds: ${renderColorList(summary.palette.bodyBackgroundColors)}
- Primary CTA backgrounds: ${renderColorList(summary.palette.primaryCtaBackgroundColors)}
- Primary text: ${renderColorList(summary.palette.primaryTextColors)}
- Card surfaces: ${renderColorList(summary.palette.cardSurfaceColors)}
- Top fonts (system fallbacks excluded): ${summary.topFonts.map((item) => `${item.value} (${item.sharePercent}%)`).join(', ') || '—'}
`;
}

function renderReport(benchmarkSummary: BenchmarkSummary): string {
  const statusLine =
    Object.entries(benchmarkSummary.scrapeStatusCounts)
      .map(([status, count]) => `${status}: ${count}`)
      .join(' · ') || 'n/a';
  const balanceNote = benchmarkSummary.isBalancedBySubNiche
    ? 'each sub-niche is capped at its quota (best-rated sites first) so no profession dominates a category'
    : 'all scraped sites are included (--all-sites), so sub-niches may be unbalanced';
  return `# Israeli Local Service Websites — Benchmark Report

- **Generated:** ${benchmarkSummary.generatedAt}
- **Sites analyzed:** ${benchmarkSummary.siteCount}
- **Scrape status:** ${statusLine}
- **Method:** Google Places (rating ≥ 4.5, ≥ 35 reviews) → Playwright mobile (390×844) DOM analysis + desktop (1440×900) capture.
- **Sampling:** ${balanceNote}.
- **Excluded as stores:** ${benchmarkSummary.excludedEcommerceSites.length > 0 ? benchmarkSummary.excludedEcommerceSites.join(', ') : 'none'} (Shopify or shopping-cart wording).

## Cross-category comparison

${renderComparisonTable(benchmarkSummary.categories)}

${benchmarkSummary.categories.map(renderCategorySection).join('\n---\n\n')}`;
}

// ---------------------------------------------------------------------------
// Entry
// ---------------------------------------------------------------------------

export async function generateReport(
  isBalancedBySubNiche: boolean = !process.argv.includes('--all-sites'),
): Promise<BenchmarkSummary> {
  const scrapeLogEntries = await readScrapeLog();
  const { siteAnalyses, excludedEcommerceSites } = await readSiteAnalyses(scrapeLogEntries);
  if (siteAnalyses.length === 0) {
    throw new Error(`NO_DATA: no ${ANALYSIS_FILE_NAME} files found under ${OUTPUT_DIR}. Run "npm run scrape" first.`);
  }

  const categorySummaries = VERTICAL_CATEGORIES.map((category) =>
    summarizeCategory(category, siteAnalyses.filter((analysis) => analysis.target.category === category), isBalancedBySubNiche),
  ).filter((summary) => summary.siteCount > 0);

  const benchmarkSummary: BenchmarkSummary = {
    generatedAt: toIsoDate(),
    siteCount: categorySummaries.reduce((total, summary) => total + summary.siteCount, 0),
    isBalancedBySubNiche,
    excludedEcommerceSites,
    scrapeStatusCounts: summarizeScrapeStatuses(scrapeLogEntries),
    categories: categorySummaries,
  };

  await writeFile(SUMMARY_FILE_PATH, JSON.stringify(benchmarkSummary, null, 2), 'utf8');
  await writeFile(REPORT_FILE_PATH, renderReport(benchmarkSummary), 'utf8');
  logInfo(`Report written: ${REPORT_FILE_PATH} (${benchmarkSummary.siteCount} sites)`);
  return benchmarkSummary;
}

if (isEntryModule(import.meta.url)) {
  generateReport()
    .then(() => process.exit(0))
    .catch((error: unknown) => {
      logError(error instanceof Error ? error.message : String(error));
      process.exit(1);
    });
}
