import { appendFile, access, mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';

import * as cheerio from 'cheerio';
import pLimit from 'p-limit';
import { chromium, type APIRequestContext, type Browser, type BrowserContext, type Page } from 'playwright';
import { ZodError } from 'zod';

import { normalizeDomain } from './collector.js';
import {
  ACCESSIBILITY_TRIGGER_TERMS,
  ACCESSIBILITY_WIDGET_SIGNATURES,
  ANALYSIS_FILE_NAME,
  BOOKING_SIGNATURES,
  BROWSER_CLOSE_TIMEOUT_MS,
  BROWSER_LOCALE,
  BROWSER_TIMEZONE_ID,
  CHAT_WIDGET_SELECTORS,
  CONSENT_ACCEPT_SELECTORS,
  CONSENT_ACCEPT_TEXTS,
  CONSENT_BANNER_APPEAR_DELAY_MS,
  CONSENT_CONTAINER_KEYWORDS,
  CONSENT_REJECT_SELECTORS,
  CONSENT_REJECT_TEXTS,
  CTA_BOOKING_TERMS,
  CTA_QUOTE_TERMS,
  DESKTOP_USER_AGENT,
  DESKTOP_VIEWPORT,
  DOM_SETTLE_MAX_WAIT_MS,
  DOM_SETTLE_QUIET_PERIOD_MS,
  ERROR_LOG_FILE_PATH,
  FORM_SUBMIT_TEXTS,
  GENERIC_ACCESSIBILITY_TRIGGER_NAME,
  ISRAELI_CITY_NAMES,
  MAX_SCROLL_STEP_COUNT,
  MAX_SITEMAP_CHILD_COUNT,
  MIN_CITY_MENTION_COUNT,
  MIN_DISTINCT_PRICE_COUNT,
  MIN_RELIABLE_SECTION_COUNT,
  MOBILE_USER_AGENT,
  MOBILE_VIEWPORT,
  NAVIGATION_PAGE_KEYWORDS,
  NAVIGATION_TIMEOUT_MS,
  NETWORK_IDLE_TIMEOUT_MS,
  NON_CONVERSION_CTA_TERMS,
  OUTPUT_DIR,
  POPUP_CLOSE_SELECTORS,
  POPUP_CLOSE_TEXTS,
  POPUP_CONTAINER_KEYWORDS,
  POPUP_DISMISS_DELAY_MS,
  POST_SCROLL_NETWORK_IDLE_TIMEOUT_MS,
  PRICE_HEADING_KEYWORDS,
  SCRAPE_CONCURRENCY,
  SCRAPE_LOG_FILE_PATH,
  SCRAPE_MAX_RETRY_COUNT,
  SCRAPE_TIMEOUT_MS,
  SCROLL_STEP_DELAY_MS,
  SCROLL_STEP_PX,
  SECTION_CHECK_MIN_PAGE_HEIGHT_VIEWPORTS,
  SECTION_KEYWORDS,
  SITEMAP_FETCH_TIMEOUT_MS,
  SOCIAL_HOST_FRAGMENTS,
  TARGETS_FILE_PATH,
  delay,
  isEntryModule,
  logError,
  logInfo,
} from './config.js';
import {
  DomExtraction,
  ScrapeLogEntry as ScrapeLogEntrySchema,
  SiteAnalysis,
  TargetsFile,
  type BusinessTarget,
  type ScrapeErrorCode,
  type ScrapeLogEntry,
  type ScrapeStatus,
} from './schema.js';

// ---------------------------------------------------------------------------
// Errors
// ---------------------------------------------------------------------------

class ScrapeError extends Error {
  constructor(
    readonly errorCode: ScrapeErrorCode,
    message: string,
  ) {
    super(`${errorCode}: ${message}`);
    this.name = 'ScrapeError';
  }
}

function classifyError(error: unknown): { errorCode: ScrapeErrorCode; errorMessage: string } {
  if (error instanceof ScrapeError) return { errorCode: error.errorCode, errorMessage: error.message };
  if (error instanceof ZodError) {
    return {
      errorCode: 'VALIDATION_ERROR',
      errorMessage: error.issues.slice(0, 5).map((issue) => `${issue.path.join('.')}: ${issue.message}`).join('; '),
    };
  }
  const errorMessage = error instanceof Error ? (error.message.split('\n')[0] ?? error.message) : String(error);
  if (error instanceof Error && error.name === 'TimeoutError') return { errorCode: 'TIMEOUT_ERROR', errorMessage };
  if (/net::ERR_|ENOTFOUND|ECONNREFUSED|ERR_NAME_NOT_RESOLVED/.test(errorMessage)) {
    return { errorCode: 'NAVIGATION_ERROR', errorMessage };
  }
  return { errorCode: 'UNKNOWN_ERROR', errorMessage };
}

/**
 * Shared between a scrape attempt and its watchdog. When the strict per-site timeout fires the attempt is
 * flagged as aborted so that it can no longer write analysis.json (it would otherwise finish in the
 * background and leave a result for a site that the log already marks as Failed).
 */
interface ScrapeAbortState {
  isAborted: boolean;
}

function throwIfAborted(abortState: ScrapeAbortState): void {
  if (abortState.isAborted) throw new ScrapeError('TIMEOUT_ERROR', 'scrape attempt aborted after exceeding its time budget');
}

// ---------------------------------------------------------------------------
// File helpers
// ---------------------------------------------------------------------------

function toSafePathSegment(value: string): string {
  return value.toLowerCase().replace(/[^a-z0-9.-]+/g, '-').replace(/^-+|-+$/g, '');
}

export function getTargetOutputDir(target: BusinessTarget): string {
  return path.join(OUTPUT_DIR, toSafePathSegment(target.category), toSafePathSegment(target.normalizedDomain));
}

function toOutputRelativePath(absolutePath: string): string {
  return path.relative(OUTPUT_DIR, absolutePath).split(path.sep).join('/');
}

async function doesFileExist(filePath: string): Promise<boolean> {
  try {
    await access(filePath);
    return true;
  } catch {
    return false;
  }
}

// ---------------------------------------------------------------------------
// Sitemap
// ---------------------------------------------------------------------------

/**
 * Uses Playwright's request client instead of Node's built-in fetch: undici can throw an uncatchable
 * assertion from a socket event when a server closes a connection mid-response, which crashed the whole run.
 */
async function fetchText(requestClient: APIRequestContext, url: string): Promise<string | null> {
  try {
    const response = await requestClient.get(url, {
      headers: { 'User-Agent': DESKTOP_USER_AGENT, Accept: 'application/xml,text/xml;q=0.9,*/*;q=0.5' },
      timeout: SITEMAP_FETCH_TIMEOUT_MS,
    });
    if (!response.ok()) return null;
    const responseText = await response.text();
    return /<(urlset|sitemapindex)[\s>]/i.test(responseText) ? responseText : null;
  } catch {
    return null;
  }
}

function extractSitemapLocations(sitemapXml: string): { pageUrls: string[]; childSitemapUrls: string[] } {
  const $ = cheerio.load(sitemapXml, { xmlMode: true });
  const pageUrls = $('url > loc').map((_, element) => $(element).text().trim()).get();
  const childSitemapUrls = $('sitemap > loc').map((_, element) => $(element).text().trim()).get();
  return { pageUrls, childSitemapUrls };
}

function toSlug(pageUrl: string): string {
  try {
    const pathname = decodeURIComponent(new URL(pageUrl).pathname);
    return pathname === '/' ? '/' : pathname.replace(/\/+$/, '');
  } catch {
    return pageUrl;
  }
}

async function extractSitemap(origin: string, requestClient: APIRequestContext): Promise<SiteAnalysis['sitemap']> {
  const sitemapCandidatePaths = ['/sitemap.xml', '/sitemap_index.xml', '/wp-sitemap.xml'];
  for (const candidatePath of sitemapCandidatePaths) {
    const rootXml = await fetchText(requestClient, `${origin}${candidatePath}`);
    if (!rootXml) continue;

    const { pageUrls, childSitemapUrls } = extractSitemapLocations(rootXml);
    const collectedPageUrls = [...pageUrls];
    const childXmls = await Promise.all(
      childSitemapUrls.slice(0, MAX_SITEMAP_CHILD_COUNT).map((childSitemapUrl) => fetchText(requestClient, childSitemapUrl)),
    );
    for (const childXml of childXmls) {
      if (childXml) collectedPageUrls.push(...extractSitemapLocations(childXml).pageUrls);
    }
    const uniqueSlugs = [...new Set(collectedPageUrls.map(toSlug))];
    return { isAvailable: true, pageCount: uniqueSlugs.length, slugs: uniqueSlugs.slice(0, 300) };
  }
  return { isAvailable: false, pageCount: 0, slugs: [] };
}

// ---------------------------------------------------------------------------
// Navigation categorization
// ---------------------------------------------------------------------------

function categorizeNavigationPage(linkText: string, href: string): string | null {
  let decodedPath = '';
  try {
    const parsedUrl = new URL(href);
    decodedPath = decodeURIComponent(parsedUrl.pathname + parsedUrl.hash);
  } catch {
    decodedPath = href;
  }
  const haystack = `${linkText} ${decodedPath}`.toLowerCase();
  for (const [pageCategory, keywords] of Object.entries(NAVIGATION_PAGE_KEYWORDS)) {
    if (keywords.some((keyword) => haystack.includes(keyword.toLowerCase()))) return pageCategory;
  }
  return null;
}

function buildNavigationInfo(
  navigationAnchors: DomExtraction['navigationAnchors'],
  finalUrl: string,
): SiteAnalysis['navigation'] {
  const siteDomain = normalizeDomain(finalUrl);
  const seenLinkKeys = new Set<string>();
  const internalLinks: SiteAnalysis['navigation']['internalLinks'] = [];

  for (const anchor of navigationAnchors) {
    if (!/^https?:/i.test(anchor.href)) continue;
    if (normalizeDomain(anchor.href) !== siteDomain) continue;
    const linkKey = `${anchor.text}|${anchor.href}`;
    if (seenLinkKeys.has(linkKey)) continue;
    seenLinkKeys.add(linkKey);
    internalLinks.push({ ...anchor, pageCategory: categorizeNavigationPage(anchor.text, anchor.href) });
  }
  const pageCategories = [
    ...new Set(internalLinks.map((link) => link.pageCategory).filter((category): category is string => category !== null)),
  ];
  return { internalLinks, pageCategories };
}

// ---------------------------------------------------------------------------
// In-page routines
// IMPORTANT: functions passed to page.evaluate() are serialized with
// Function.prototype.toString(). They must not reference anything from module
// scope — every helper is declared inside, every input arrives as an argument.
// ---------------------------------------------------------------------------

/**
 * tsx/esbuild (keepNames) wraps named inner functions with `__name(...)`.
 * That helper does not exist in the page, so we define a no-op shim before any script runs.
 */
export const ESBUILD_NAME_SHIM_SCRIPT = 'window.__name = window.__name || function (target) { return target; };';

export interface OverlayClearInput {
  rejectTexts: readonly string[];
  closeTexts: readonly string[];
  acceptTexts: readonly string[];
  rejectSelectors: readonly string[];
  closeSelectors: readonly string[];
  acceptSelectors: readonly string[];
  consentKeywords: readonly string[];
  popupKeywords: readonly string[];
  shouldHideRemaining: boolean;
}

export interface OverlayClearResult {
  clickedCount: number;
  hiddenCount: number;
}

/**
 * Clears cookie/consent bars and modal popups. Preference order: decline non-essential > close/dismiss > accept.
 * Anything that is still covering the page afterwards is hidden (display:none), so it cannot obscure screenshots.
 */
export async function clearOverlaysInPage(input: OverlayClearInput): Promise<OverlayClearResult> {
  const MAX_ROUND_COUNT = 3;
  const ROUND_DELAY_MS = 250;
  const MAX_CONSENT_CONTAINER_TEXT_LENGTH = 900;
  const MIN_POPUP_VIEWPORT_SHARE = 0.25;
  const MIN_HIDDEN_POPUP_VIEWPORT_SHARE = 0.3;
  const MIN_CONSENT_BAR_HEIGHT_PX = 40;

  let clickedCount = 0;
  let hiddenCount = 0;
  const viewportAreaPx = window.innerWidth * window.innerHeight;
  const wait = (durationMs: number) => new Promise((resolve) => setTimeout(resolve, durationMs));
  const normalizeLabel = (value: string | null | undefined): string =>
    (value ?? '').replace(/\s+/g, ' ').trim().toLowerCase();
  const isVisible = (element: Element): boolean => {
    const rect = element.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    const style = getComputedStyle(element);
    return style.display !== 'none' && style.visibility !== 'hidden';
  };
  const attributeText = (element: Element): string =>
    `${element.id} ${element.getAttribute('class') ?? ''} ${element.getAttribute('aria-label') ?? ''}`.toLowerCase();
  const containsAnyKeyword = (haystack: string, keywords: readonly string[]): boolean =>
    keywords.some((keyword) => haystack.includes(keyword.toLowerCase()));
  const isPinned = (element: Element): boolean => {
    const position = getComputedStyle(element).position;
    return position === 'fixed' || position === 'sticky';
  };
  const isDialog = (element: Element): boolean =>
    element.getAttribute('role') === 'dialog' || element.getAttribute('aria-modal') === 'true';
  const findOverlayAncestor = (element: Element): Element | null => {
    let current: Element | null = element;
    while (current && current !== document.body && current !== document.documentElement) {
      if (isPinned(current) || isDialog(current)) return current;
      current = current.parentElement;
    }
    return null;
  };
  const isConsentContainer = (container: Element): boolean => {
    if (containsAnyKeyword(attributeText(container), input.consentKeywords)) return true;
    const containerText = normalizeLabel(container.textContent);
    return containerText.length < MAX_CONSENT_CONTAINER_TEXT_LENGTH && containsAnyKeyword(containerText, input.consentKeywords);
  };
  const viewportShareOf = (element: Element): number => {
    const rect = element.getBoundingClientRect();
    return (rect.width * rect.height) / viewportAreaPx;
  };
  const isPopupContainer = (container: Element): boolean =>
    isDialog(container) ||
    containsAnyKeyword(attributeText(container), input.popupKeywords) ||
    viewportShareOf(container) >= MIN_POPUP_VIEWPORT_SHARE;
  const labelOf = (element: Element): string =>
    normalizeLabel((element as HTMLInputElement).value || element.textContent || element.getAttribute('aria-label') || element.getAttribute('title'));
  const isNavigatingLink = (element: Element): boolean => {
    const href = element.getAttribute('href');
    return element.tagName === 'A' && !!href && !/^(#|javascript:)/i.test(href.trim());
  };
  const clickElement = (element: Element): boolean => {
    try {
      (element as HTMLElement).click();
      clickedCount++;
      return true;
    } catch {
      return false;
    }
  };
  const clickFirstMatchingSelector = (selectors: readonly string[], isAllowed: (element: Element) => boolean): boolean => {
    for (const selector of selectors) {
      let matches: Element[] = [];
      try {
        matches = Array.from(document.querySelectorAll(selector));
      } catch {
        continue; // selector not supported by this engine
      }
      const target = matches.find((element) => isVisible(element) && !isNavigatingLink(element) && isAllowed(element));
      if (target && clickElement(target)) return true;
    }
    return false;
  };

  const CLICKABLE_SELECTOR =
    'button, a, [role="button"], input[type="button"], input[type="submit"], [class*="close" i], [class*="dismiss" i]';
  const clickFirstMatchingLabel = (labels: readonly string[], isAllowed: (element: Element, overlay: Element) => boolean): boolean => {
    const normalizedLabels = labels.map(normalizeLabel);
    const clickables = Array.from(document.querySelectorAll(CLICKABLE_SELECTOR));
    for (const element of clickables) {
      if (!isVisible(element) || isNavigatingLink(element)) continue;
      const label = labelOf(element);
      if (!label || label.length > 30 || !normalizedLabels.includes(label)) continue;
      const overlay = findOverlayAncestor(element);
      if (overlay && isAllowed(element, overlay) && clickElement(element)) return true;
    }
    return false;
  };

  const isConsentOverlay = (_element: Element, overlay: Element): boolean => isConsentContainer(overlay);
  const isConsentOrPopupOverlay = (_element: Element, overlay: Element): boolean =>
    isConsentContainer(overlay) || isPopupContainer(overlay);

  for (let roundIndex = 0; roundIndex < MAX_ROUND_COUNT; roundIndex++) {
    const clickedCountBeforeRound = clickedCount;
    const wasHandledByDecline =
      clickFirstMatchingSelector(input.rejectSelectors, () => true) ||
      clickFirstMatchingLabel(input.rejectTexts, isConsentOverlay);
    const wasHandledByClose =
      !wasHandledByDecline &&
      (clickFirstMatchingSelector(input.closeSelectors, (element) => {
        const overlay = findOverlayAncestor(element);
        return !!overlay && isConsentOrPopupOverlay(element, overlay);
      }) ||
        clickFirstMatchingLabel(input.closeTexts, isConsentOrPopupOverlay));
    if (!wasHandledByDecline && !wasHandledByClose) {
      // opting in is a last resort, and only inside an overlay that really is a consent notice
      clickFirstMatchingSelector(input.acceptSelectors, () => true) ||
        clickFirstMatchingLabel(input.acceptTexts, isConsentOverlay);
    }
    if (clickedCount === clickedCountBeforeRound) break;
    await wait(ROUND_DELAY_MS);
  }

  if (input.shouldHideRemaining) {
    const hiddenRoots: Element[] = [];
    for (const element of Array.from(document.querySelectorAll('body *')).slice(0, 6000)) {
      if (hiddenRoots.some((root) => root.contains(element))) continue;
      if (!isPinned(element) || !isVisible(element)) continue;
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      const isConsentBar = rect.height >= MIN_CONSENT_BAR_HEIGHT_PX && isConsentContainer(element);
      const isCoveringPopup =
        style.pointerEvents !== 'none' &&
        (isDialog(element) || containsAnyKeyword(attributeText(element), input.popupKeywords)) &&
        viewportShareOf(element) >= MIN_HIDDEN_POPUP_VIEWPORT_SHARE;
      if (!isConsentBar && !isCoveringPopup) continue;
      (element as HTMLElement).style.setProperty('display', 'none', 'important');
      hiddenRoots.push(element);
      hiddenCount++;
    }
    if (hiddenCount > 0) {
      // modals usually lock page scrolling; restore it so auto-scroll can still trigger lazy content
      for (const root of [document.documentElement, document.body]) {
        if (root && getComputedStyle(root).overflowY === 'hidden') root.style.setProperty('overflow-y', 'auto', 'important');
      }
    }
  }
  return { clickedCount, hiddenCount };
}

export interface ChatWidgetVisibilityInput {
  selectors: readonly string[];
  isHidden: boolean;
}

/** Hides third-party chat launchers while screenshots are taken, and restores them before the DOM is analysed. */
export function setChatWidgetVisibilityInPage(input: ChatWidgetVisibilityInput): void {
  const styleElementId = '__scrape-chat-widget-hide';
  const existingStyleElement = document.getElementById(styleElementId);
  if (!input.isHidden) {
    existingStyleElement?.remove();
    return;
  }
  if (existingStyleElement) return;
  const styleElement = document.createElement('style');
  styleElement.id = styleElementId;
  styleElement.textContent = input.selectors.map((selector) => `${selector}{display:none !important}`).join('\n');
  (document.head ?? document.documentElement).appendChild(styleElement);
}

export interface DomSettleInput {
  quietPeriodMs: number;
  maxWaitMs: number;
}

/** Resolves when the DOM has stopped receiving new nodes for `quietPeriodMs`, or after `maxWaitMs`. */
export function waitForDomSettledInPage(input: DomSettleInput): Promise<void> {
  return new Promise<void>((resolve) => {
    let hasFinished = false;
    let quietTimer: ReturnType<typeof setTimeout> | undefined;
    let maxWaitTimer: ReturnType<typeof setTimeout> | undefined;
    const observer = new MutationObserver(() => {
      clearTimeout(quietTimer);
      quietTimer = setTimeout(finish, input.quietPeriodMs);
    });
    function finish(): void {
      if (hasFinished) return;
      hasFinished = true;
      observer.disconnect();
      clearTimeout(quietTimer);
      clearTimeout(maxWaitTimer);
      resolve();
    }
    observer.observe(document.documentElement, { childList: true, subtree: true });
    quietTimer = setTimeout(finish, input.quietPeriodMs);
    maxWaitTimer = setTimeout(finish, input.maxWaitMs);
  });
}

interface AutoScrollInput {
  scrollStepPx: number;
  scrollStepDelayMs: number;
  maxScrollStepCount: number;
}

async function autoScrollInPage(input: AutoScrollInput): Promise<void> {
  const wait = (durationMs: number) => new Promise((resolve) => setTimeout(resolve, durationMs));
  let previousScrollY = -1;
  for (let stepIndex = 0; stepIndex < input.maxScrollStepCount; stepIndex++) {
    // 'instant': sites with CSS `scroll-behavior: smooth` would otherwise animate every step (and the scroll back to top)
    window.scrollBy({ top: input.scrollStepPx, left: 0, behavior: 'instant' });
    await wait(input.scrollStepDelayMs);
    const isAtBottom = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2;
    if (isAtBottom || window.scrollY === previousScrollY) break;
    previousScrollY = window.scrollY;
  }
}

export interface DomExtractorInput {
  viewportHeightPx: number;
  sectionKeywords: Record<string, readonly string[]>;
  priceHeadingKeywords: readonly string[];
  minDistinctPriceCount: number;
  cityNames: readonly string[];
  minCityMentionCount: number;
  bookingSignatures: Record<string, readonly string[]>;
  accessibilityWidgetSignatures: Record<string, readonly string[]>;
  accessibilityTriggerTerms: readonly string[];
  genericAccessibilityTriggerName: string;
  formSubmitTexts: readonly string[];
  nonConversionCtaTerms: readonly string[];
  socialHostFragments: readonly string[];
  ctaBookingTerms: readonly string[];
  ctaQuoteTerms: readonly string[];
}

export function extractDomInPage(input: DomExtractorInput): DomExtraction {
  const viewportHeightPx = input.viewportHeightPx;
  const MAX_SCANNED_ELEMENT_COUNT = 6000;

  // ----- generic helpers -----
  const cleanText = (value: string | null | undefined): string => (value ?? '').replace(/\s+/g, ' ').trim();
  /** innerText excludes <style>/<script> content and hidden text, unlike textContent. */
  const visibleText = (element: Element): string => cleanText((element as HTMLElement).innerText ?? element.textContent);
  const lowerCase = (value: string): string => value.toLowerCase();
  const WIDGET_CHROME_SELECTOR =
    '[class*="access" i], [id*="access" i], [class*="a11y" i], [class*="onetap" i], [id^="enable" i], [class*="userway" i], [class*="equalweb" i], [class*="lang" i], [class*="wpml" i], [class*="gtranslate" i], [class*="cookie" i], [class*="consent" i]';
  const CAROUSEL_CONTROL_SELECTOR =
    '[class*="pagination" i], [class*="bullet" i], [class*="dots" i], [class*="slick-dot" i], [class*="arrow" i]';
  const CAROUSEL_CLONE_SELECTOR = '.slick-cloned, .swiper-slide-duplicate, .owl-item.cloned, [data-swiper-slide-index][aria-hidden="true"]';
  const MENU_SELECTOR = 'nav, [role="menu"], [role="menubar"], [class*="menu" i]';
  const unique = <T,>(values: T[]): T[] => [...new Set(values)];
  const isVisible = (element: Element): boolean => {
    const rect = element.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    const style = getComputedStyle(element);
    return style.display !== 'none' && style.visibility !== 'hidden' && Number(style.opacity) > 0.05;
  };
  const absoluteTopPx = (element: Element): number => element.getBoundingClientRect().top + window.scrollY;
  const isAboveTheFold = (element: Element): boolean => {
    if (!isVisible(element)) return false;
    const rect = element.getBoundingClientRect();
    const style = getComputedStyle(element);
    const topPx = style.position === 'fixed' ? rect.top : rect.top + window.scrollY;
    return topPx < viewportHeightPx && topPx + rect.height > 0;
  };
  const parsePx = (value: string): number | null => {
    const parsedValue = parseFloat(value);
    return Number.isFinite(parsedValue) ? Math.round(parsedValue * 10) / 10 : null;
  };
  const toHexColor = (cssColor: string | null | undefined): string | null => {
    if (!cssColor) return null;
    const match = cssColor.match(/rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)(?:[,\s/]+([\d.]+%?))?\s*\)/i);
    if (!match) return null;
    const alphaText = match[4];
    const alpha = alphaText === undefined ? 1 : alphaText.endsWith('%') ? parseFloat(alphaText) / 100 : parseFloat(alphaText);
    if (alpha < 0.1) return null;
    return '#' + [match[1], match[2], match[3]].map((channel) => Number(channel).toString(16).padStart(2, '0')).join('');
  };
  const pickMostFrequent = (values: (string | null)[]): string | null => {
    const countByValue = new Map<string, number>();
    for (const value of values) if (value) countByValue.set(value, (countByValue.get(value) ?? 0) + 1);
    let bestValue: string | null = null;
    let bestCount = 0;
    countByValue.forEach((count, value) => {
      if (count > bestCount) {
        bestValue = value;
        bestCount = count;
      }
    });
    return bestValue;
  };
  const primaryFontFamily = (fontFamily: string): string =>
    cleanText((fontFamily.split(',')[0] ?? '').replace(/["']/g, ''));
  const absoluteHref = (element: Element): string | null => {
    const rawHref = element.getAttribute('href');
    if (!rawHref) return null;
    try {
      return new URL(rawHref, location.href).href;
    } catch {
      return rawHref;
    }
  };
  /** Nearest opaque background at or above an element; null when the chain up to <html> is transparent. */
  const effectiveBackgroundOf = (element: Element | null): string | null => {
    let current = element;
    while (current) {
      const color = toHexColor(getComputedStyle(current).backgroundColor);
      if (color) return color;
      current = current.parentElement;
    }
    return null;
  };
  /**
   * Like Element.closest, but never matches <body>/<html>. Themes put classes such as "…menu…", "…lang…" or
   * "…a11y…" on <body>, which would make `closest(selector)` true for EVERY element on the page.
   */
  const closestWithinBody = (element: Element, selector: string): Element | null => {
    let current: Element | null = element;
    while (current && current !== document.body && current !== document.documentElement) {
      if (current.matches(selector)) return current;
      current = current.parentElement;
    }
    return null;
  };
  const isPinnedOrInsidePinned = (element: Element): boolean => {
    let current: Element | null = element;
    while (current && current !== document.body) {
      const position = getComputedStyle(current).position;
      if (position === 'fixed' || position === 'sticky') return true;
      current = current.parentElement;
    }
    return false;
  };

  const allElements = Array.from(document.querySelectorAll('body *')).slice(0, MAX_SCANNED_ELEMENT_COUNT);
  const bodyText = document.body?.innerText ?? '';
  const htmlSignature = document.documentElement.outerHTML.toLowerCase();

  // ----- SEO -----
  const readHeadingText = (heading: Element): string =>
    cleanText(
      visibleText(heading) ||
        heading.getAttribute('aria-label') ||
        heading.querySelector('img')?.getAttribute('alt') ||
        heading.textContent,
    );
  const h1Elements = Array.from(document.querySelectorAll('h1'));
  const h1ElementsWithText = h1Elements.filter((heading) => readHeadingText(heading).length > 0);
  const firstH1 = h1ElementsWithText.find(isVisible) ?? h1ElementsWithText[0] ?? null;
  const readHeadingTexts = (selector: string, maxCount: number): string[] =>
    unique(
      Array.from(document.querySelectorAll(selector))
        .filter((heading) => !heading.closest(CAROUSEL_CLONE_SELECTOR)) // slider clones would repeat the same heading
        .map(readHeadingText)
        .filter(Boolean),
    ).slice(0, maxCount);
  const schemaScripts = Array.from(document.querySelectorAll('script[type="application/ld+json"]'));
  const schemaTypes: string[] = [];
  const collectSchemaTypes = (node: unknown): void => {
    if (Array.isArray(node)) {
      node.forEach(collectSchemaTypes);
      return;
    }
    if (node && typeof node === 'object') {
      const record = node as Record<string, unknown>;
      const typeValue = record['@type'];
      if (typeof typeValue === 'string') schemaTypes.push(typeValue);
      if (Array.isArray(typeValue)) typeValue.forEach((item) => typeof item === 'string' && schemaTypes.push(item));
      if (record['@graph']) collectSchemaTypes(record['@graph']);
    }
  };
  schemaScripts.forEach((script) => {
    try {
      collectSchemaTypes(JSON.parse(script.textContent ?? ''));
    } catch {
      // malformed JSON-LD
    }
  });

  const seo = {
    title: cleanText(document.title) || null,
    metaDescription: cleanText(document.querySelector('meta[name="description" i]')?.getAttribute('content')) || null,
    h1: firstH1 ? { text: readHeadingText(firstH1), fontSizePx: parsePx(getComputedStyle(firstH1).fontSize) } : null,
    h1Count: h1Elements.length,
    h2Texts: readHeadingTexts('h2', 80),
    h3Texts: readHeadingTexts('h3', 120),
    hasSchemaMarkup: schemaScripts.length > 0,
    schemaTypes: unique(schemaTypes),
    htmlLang: document.documentElement.getAttribute('lang'),
    htmlDir: document.documentElement.getAttribute('dir'),
  };

  // ----- Contacts -----
  const anchors = Array.from(document.querySelectorAll('a[href]'));
  const telAnchors = anchors.filter((anchor) => /^tel:/i.test(anchor.getAttribute('href') ?? ''));
  const whatsappAnchors = anchors.filter((anchor) => /wa\.me|whatsapp\.com|whatsapp:\/\//i.test(anchor.getAttribute('href') ?? ''));
  const mailAnchors = anchors.filter((anchor) => /^mailto:/i.test(anchor.getAttribute('href') ?? ''));
  const MAP_LINK_PATTERN = /waze\.com|maps\.google|google\.[a-z.]+\/maps|goo\.gl\/maps|maps\.app\.goo\.gl/i;
  const mapAnchors = anchors.filter((anchor) => {
    const href = anchor.getAttribute('href') ?? '';
    const isReviewerProfile = /\/maps\/contrib\//i.test(href); // embedded Google-review author links
    return MAP_LINK_PATTERN.test(href) && !isReviewerProfile;
  });
  const normalizePhone = (rawPhone: string): string => {
    let digits = rawPhone.replace(/[^\d*+]/g, '');
    if (/^\d{3,5}\*$/.test(digits)) digits = '*' + digits.slice(0, -1); // "9865*" → "*9865"
    if (digits.startsWith('+972')) digits = '0' + digits.slice(4);
    else if (digits.startsWith('972') && digits.length >= 11) digits = '0' + digits.slice(3);
    return digits.replace(/\+/g, '');
  };
  /** Israeli landline/mobile/VoIP, 1-700/1-800/1-599 numbers and *NNNN short codes. Everything else is noise. */
  const isIsraeliPhone = (phone: string): boolean =>
    /^0(?:[23489]\d{7}|5\d{8}|7\d{8})$/.test(phone) || /^1(?:700|800|599)\d{6}$/.test(phone) || /^\*\d{3,5}$/.test(phone);
  const israeliPhonePattern =
    /(?:\+972[-\s]?|(?<![\d])0)(?:5\d|7\d|[23489])[-\s]?\d{3}[-\s]?\d{4}(?!\d)|(?<![\d])1[-\s]?(?:700|800|599)[-\s]?\d{3}[-\s]?\d{3}(?!\d)|(?<![\d\w])\*\d{3,4}(?!\d)/g;
  const textPhones = bodyText.match(israeliPhonePattern) ?? [];
  const telPhones = telAnchors.map((anchor) => {
    const rawValue = (anchor.getAttribute('href') ?? '').replace(/^tel:/i, '');
    try {
      return decodeURIComponent(rawValue);
    } catch {
      return rawValue;
    }
  });
  const contacts = {
    phoneNumbers: unique([...telPhones, ...textPhones].map(normalizePhone).filter(isIsraeliPhone)),
    whatsappLinks: unique(whatsappAnchors.map((anchor) => absoluteHref(anchor) ?? '')).filter(Boolean),
    emailLinks: unique(
      mailAnchors.map((anchor) => {
        const address = (anchor.getAttribute('href') ?? '').replace(/^mailto:/i, '').split('?')[0] ?? '';
        try {
          return decodeURIComponent(address).trim().toLowerCase();
        } catch {
          return address.trim().toLowerCase();
        }
      }),
    ).filter(Boolean),
    navigationLinks: unique(mapAnchors.map((anchor) => absoluteHref(anchor) ?? '')).filter(Boolean),
  };

  // ----- Forms -----
  const isFieldElement = (element: Element): boolean => {
    if (element.tagName === 'TEXTAREA' || element.tagName === 'SELECT') return true;
    const inputType = (element.getAttribute('type') ?? 'text').toLowerCase();
    return !['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(inputType);
  };
  const fieldTypeOf = (field: Element): string =>
    field.tagName === 'INPUT' ? (field.getAttribute('type') ?? 'text').toLowerCase() : field.tagName.toLowerCase();
  const fieldLabelOf = (field: Element): string => {
    const labelElement = (field as HTMLInputElement).labels?.[0];
    return cleanText(
      field.getAttribute('placeholder') ||
        field.getAttribute('aria-label') ||
        (labelElement ? visibleText(labelElement) : '') ||
        field.getAttribute('name'),
    );
  };
  const SEARCH_FIELD_PATTERN = /search|חיפוש|חפש|^s$|^q$/i;
  const isSearchForm = (fields: Element[], container: Element): boolean =>
    container.getAttribute('role') === 'search' ||
    /search/i.test(container.getAttribute('class') ?? '') ||
    (fields.length === 1 && !!fields[0] && SEARCH_FIELD_PATTERN.test(`${fields[0].getAttribute('name') ?? ''} ${fieldLabelOf(fields[0])}`));
  /** A lead form collects contact details: at least one free-text/tel/email field, not a search or select-only menu. */
  const isLeadForm = (fields: Element[]): boolean =>
    fields.some((field) => ['text', 'tel', 'email', 'textarea', 'number'].includes(fieldTypeOf(field)));
  const describeForm = (fields: Element[], container: Element) => ({
    fieldCount: fields.length,
    fieldTypes: fields.map(fieldTypeOf),
    placeholders: fields.map(fieldLabelOf).filter(Boolean),
    isLeadForm: isLeadForm(fields),
    isAboveTheFold: fields.some(isAboveTheFold) || isAboveTheFold(container),
  });
  const forms = Array.from(document.querySelectorAll('form'))
    .map((form) => ({ form, fields: Array.from(form.querySelectorAll('input, textarea, select')).filter(isFieldElement).filter(isVisible) }))
    .filter((entry) => entry.fields.length > 0 && !isSearchForm(entry.fields, entry.form))
    .map((entry) => describeForm(entry.fields, entry.form));
  const orphanFields = Array.from(document.querySelectorAll('input, textarea, select'))
    .filter((field) => !field.closest('form') && !closestWithinBody(field, MENU_SELECTOR))
    .filter(isFieldElement)
    .filter(isVisible);
  if (orphanFields.length >= 2 && orphanFields[0] && !isSearchForm(orphanFields, orphanFields[0])) {
    forms.push(describeForm(orphanFields, orphanFields[0]));
  }

  // ----- CTAs (conversion-oriented only) -----
  type CtaKindValue = DomExtraction['callsToAction'][number]['ctaKind'];
  const accessibilityTerms = input.accessibilityTriggerTerms.map(lowerCase);
  const nonConversionTerms = input.nonConversionCtaTerms.map(lowerCase);
  const formSubmitTexts = input.formSubmitTexts.map(lowerCase);
  const bookingTerms = input.ctaBookingTerms.map(lowerCase);
  const quoteTerms = input.ctaQuoteTerms.map(lowerCase);
  const NON_CTA_TEXT_PATTERN = /^(\d+|[+\-<>›‹«»×✕☰])$/;
  const RATING_BADGE_PATTERN = /\d.*(ביקורות|ביקורת|reviews)|^★|^⭐/i;

  const hasAccessibilityVocabulary = (element: Element, labelText: string): boolean => {
    const haystack = lowerCase(
      `${labelText} ${element.getAttribute('aria-label') ?? ''} ${element.getAttribute('title') ?? ''} ${element.id} ${element.getAttribute('class') ?? ''}`,
    );
    return accessibilityTerms.some((term) => haystack.includes(term));
  };
  const isNonConversionLabel = (labelText: string): boolean => {
    const normalizedLabel = lowerCase(labelText);
    return nonConversionTerms.some((term) => normalizedLabel === term || (term.length >= 6 && normalizedLabel.includes(term)));
  };
  const isFormSubmitControl = (element: Element, labelText: string): boolean => {
    const isSubmitType = (element.getAttribute('type') ?? '').toLowerCase() === 'submit';
    const isInsideForm = !!element.closest('form');
    return (isSubmitType || isInsideForm) && formSubmitTexts.includes(lowerCase(labelText));
  };
  const isAccordionTrigger = (element: Element, labelText: string): boolean =>
    element.hasAttribute('aria-expanded') || !!element.closest('details, summary') || /\?$/.test(labelText);
  const classifyCta = (labelText: string, href: string | null): CtaKindValue => {
    const normalizedLabel = lowerCase(labelText);
    if (href && /^tel:/i.test(href)) return 'ClickToCall';
    if (href && /wa\.me|whatsapp\.com|whatsapp:\/\//i.test(href)) return 'Whatsapp';
    if (href && /^mailto:/i.test(href)) return 'Email';
    if (href && MAP_LINK_PATTERN.test(href)) return 'Navigation';
    if (bookingTerms.some((term) => normalizedLabel.includes(term))) return 'Booking';
    if (quoteTerms.some((term) => normalizedLabel.includes(term))) return 'Quote';
    return 'Generic';
  };

  const ctaCandidates = Array.from(
    document.querySelectorAll('a, button, [role="button"], input[type="submit"], input[type="button"]'),
  ).filter(isVisible);
  const seenCtaKeys = new Set<string>();
  const callsToAction: DomExtraction['callsToAction'] = [];
  for (const element of ctaCandidates) {
    // a nested link/button inside another candidate is evaluated via its outer element
    if (element.parentElement?.closest('a, button')) continue;
    if (closestWithinBody(element, WIDGET_CHROME_SELECTOR) || closestWithinBody(element, CAROUSEL_CONTROL_SELECTOR)) continue;
    const labelText = cleanText(
      (element as HTMLInputElement).value ||
        visibleText(element) ||
        element.getAttribute('aria-label') ||
        element.getAttribute('title') ||
        element.querySelector('img')?.getAttribute('alt'),
    );
    // empty / icon-only controls without any accessible name (hamburger icons, carousel arrows) are not conversion CTAs
    if (labelText.length < 2 || labelText.length > 40 || NON_CTA_TEXT_PATTERN.test(labelText)) continue;
    const href = absoluteHref(element);
    if (href && input.socialHostFragments.some((fragment) => href.toLowerCase().includes(fragment))) continue;
    if (hasAccessibilityVocabulary(element, labelText)) continue;
    if (isNonConversionLabel(labelText)) continue;
    if (isFormSubmitControl(element, labelText)) continue;
    if (isAccordionTrigger(element, labelText)) continue;
    if (RATING_BADGE_PATTERN.test(labelText)) continue;

    const ctaKind = classifyCta(labelText, href);
    const isContactCta = ctaKind === 'ClickToCall' || ctaKind === 'Whatsapp' || ctaKind === 'Email' || ctaKind === 'Navigation';
    const style = getComputedStyle(element);
    const backgroundColor = toHexColor(style.backgroundColor);
    const className = (element.getAttribute('class') ?? '').toLowerCase();
    const standsOutFromBackground = backgroundColor !== null && backgroundColor !== (effectiveBackgroundOf(element.parentElement) ?? '#ffffff');
    const hasVisibleBorder = parseFloat(style.borderTopWidth) > 0 && style.borderTopStyle !== 'none' && !!toHexColor(style.borderTopColor);
    const hasButtonShape =
      element.tagName === 'BUTTON' || element.tagName === 'INPUT' || standsOutFromBackground || /btn|button|cta/.test(className) || hasVisibleBorder;
    if (!hasButtonShape && !isContactCta) continue;
    if (closestWithinBody(element, MENU_SELECTOR) && !standsOutFromBackground && !isContactCta) continue;
    const ctaKey = `${labelText}|${href ?? ''}`;
    if (seenCtaKeys.has(ctaKey)) continue;
    seenCtaKeys.add(ctaKey);
    callsToAction.push({
      text: labelText,
      href,
      backgroundColor,
      textColor: toHexColor(style.color),
      isAboveTheFold: isAboveTheFold(element),
      ctaKind,
    });
    if (callsToAction.length >= 60) break;
  }

  // ----- Floating / sticky elements -----
  const WHATSAPP_WIDGET_PATTERN = /whatsapp|joinchat|qlwapp|ht-ctc|(^|[\s_-])wa[-_](fab|btn|button|float|widget)/;
  const floatingRoots: Element[] = [];
  const floatingElements: DomExtraction['floatingElements'] = [];
  for (const element of allElements) {
    const style = getComputedStyle(element);
    if (style.position !== 'fixed' && style.position !== 'sticky') continue;
    if (!isVisible(element)) continue;
    if (floatingRoots.some((root) => root.contains(element))) continue;
    floatingRoots.push(element);

    const rect = element.getBoundingClientRect();
    const isFullWidthTopBar = rect.top <= 5 && rect.width >= window.innerWidth * 0.9;
    const pinnedEdge =
      rect.bottom >= window.innerHeight - 100 && !isFullWidthTopBar
        ? 'bottom'
        : rect.top <= 100
          ? 'top'
          : rect.left <= 40
            ? 'left'
            : rect.right >= window.innerWidth - 40
              ? 'right'
              : 'unknown';
    const innerAnchors = element.tagName === 'A' ? [element] : Array.from(element.querySelectorAll('a[href]'));
    const href = innerAnchors[0] ? absoluteHref(innerAnchors[0]) : null;
    const description =
      visibleText(element).slice(0, 80) ||
      cleanText(element.getAttribute('aria-label') ?? innerAnchors[0]?.getAttribute('aria-label')) ||
      `${element.tagName.toLowerCase()}${element.id ? '#' + element.id : ''}`;
    // A sticky site header / top bar that merely contains a phone or WhatsApp link is not a floating call-to-action button.
    const isStickyTopBar = pinnedEdge === 'top' && rect.width >= window.innerWidth * 0.85;
    const anchorHrefs = innerAnchors.map((anchor) => (anchor.getAttribute('href') ?? '').toLowerCase());
    const classAndId = `${element.id} ${element.getAttribute('class') ?? ''}`.toLowerCase();
    floatingElements.push({
      description,
      position: style.position as 'fixed' | 'sticky',
      pinnedEdge,
      href,
      isWhatsapp: !isStickyTopBar && (anchorHrefs.some((anchorHref) => /wa\.me|whatsapp/.test(anchorHref)) || WHATSAPP_WIDGET_PATTERN.test(classAndId)),
      isClickToCall: !isStickyTopBar && anchorHrefs.some((anchorHref) => anchorHref.startsWith('tel:')),
    });
    if (floatingElements.length >= 20) break;
  }

  // ----- Sections -----
  // A page is cut into vertical "blocks": descend from <body>, unwrap single-child wrapper chains, keep
  // semantic sections whole, split tall generic containers, and cut article-style content at its headings.
  interface SectionBlock {
    elements: Element[];
    topPx: number;
    bottomPx: number;
  }
  interface MeasuredRect {
    topPx: number;
    bottomPx: number;
    leftPx: number;
    rightPx: number;
  }
  const MIN_BLOCK_HEIGHT_PX = 60;
  const MIN_HERO_HEIGHT_PX = 160;
  const MAX_UNSPLIT_BLOCK_HEIGHT_PX = viewportHeightPx * 1.5;
  const MAX_UNSPLIT_SEMANTIC_SECTION_HEIGHT_PX = viewportHeightPx * 4;
  const MAX_SPLIT_DEPTH = 15;
  const MAX_NOISE_SECTION_HEIGHT_PX = 150;
  const MIN_BAND_WIDTH_SHARE = 0.85;
  const SEMANTIC_SECTION_SELECTOR = 'section, article, footer, [data-element_type="section"], [role="contentinfo"]';
  const NON_RENDERED_TAGS = ['SCRIPT', 'STYLE', 'NOSCRIPT', 'LINK', 'TEMPLATE', 'svg'];
  const PROSE_TAG_PATTERN = /^(P|H[1-6]|UL|OL|BLOCKQUOTE|FIGURE|IMG|TABLE|HR|BR)$/;

  /** Document-space box. A zero-height wrapper whose children overflow (floats) is measured by those children. */
  const measure = (element: Element): MeasuredRect => {
    const rect = element.getBoundingClientRect();
    let topPx = rect.top + window.scrollY;
    let bottomPx = rect.bottom + window.scrollY;
    let leftPx = rect.left;
    let rightPx = rect.right;
    if (rect.height < 2) {
      let hasMeasuredChild = false;
      for (const child of Array.from(element.children)) {
        const childRect = child.getBoundingClientRect();
        if (childRect.height < 1 || childRect.width < 1) continue;
        topPx = hasMeasuredChild ? Math.min(topPx, childRect.top + window.scrollY) : childRect.top + window.scrollY;
        bottomPx = hasMeasuredChild ? Math.max(bottomPx, childRect.bottom + window.scrollY) : childRect.bottom + window.scrollY;
        leftPx = hasMeasuredChild ? Math.min(leftPx, childRect.left) : childRect.left;
        rightPx = hasMeasuredChild ? Math.max(rightPx, childRect.right) : childRect.right;
        hasMeasuredChild = true;
      }
    }
    return { topPx, bottomPx, leftPx, rightPx };
  };
  const heightOf = (element: Element): number => {
    const box = measure(element);
    return box.bottomPx - box.topPx;
  };
  const toBlock = (elements: Element[]): SectionBlock => {
    const boxes = elements.map(measure);
    return {
      elements,
      topPx: Math.min(...boxes.map((box) => box.topPx)),
      bottomPx: Math.max(...boxes.map((box) => box.bottomPx)),
    };
  };
  const blockHeightPx = (block: SectionBlock): number => block.bottomPx - block.topPx;
  /** Absolutely positioned decoration (grid lines, background layers) covers its parent; real bands do not. */
  const isDecorativeOverlay = (child: Element, container: Element): boolean => {
    if (getComputedStyle(child).position !== 'absolute') return false;
    const childBox = measure(child);
    const containerBox = measure(container);
    const coversContainer = childBox.bottomPx - childBox.topPx >= (containerBox.bottomPx - containerBox.topPx) * 0.9;
    const isBand = child.getBoundingClientRect().width >= window.innerWidth * MIN_BAND_WIDTH_SHARE;
    const hasFlowSibling = Array.from(container.children).some(
      (sibling) => sibling !== child && getComputedStyle(sibling).position !== 'absolute' && heightOf(sibling) >= MIN_BLOCK_HEIGHT_PX,
    );
    return coversContainer && (hasFlowSibling || !isBand);
  };
  const flowChildrenOf = (container: Element): Element[] =>
    Array.from(container.children).filter((child) => {
      if (NON_RENDERED_TAGS.includes(child.tagName)) return false;
      const style = getComputedStyle(child);
      if (style.display === 'none' || style.visibility === 'hidden' || style.position === 'fixed') return false;
      if (heightOf(child) < MIN_BLOCK_HEIGHT_PX) return false;
      return !isDecorativeOverlay(child, container);
    });
  /** Every rendered child, including small ones (headings are usually shorter than MIN_BLOCK_HEIGHT_PX). */
  const renderedChildrenOf = (container: Element): Element[] =>
    Array.from(container.children).filter((child) => {
      if (NON_RENDERED_TAGS.includes(child.tagName)) return false;
      const style = getComputedStyle(child);
      return style.display !== 'none' && style.visibility !== 'hidden' && style.position !== 'fixed' && heightOf(child) > 0;
    });
  /** Two blocks sit side by side (columns) when they share most of their height but little of their width. */
  const areSideBySide = (first: Element, second: Element): boolean => {
    const firstBox = measure(first);
    const secondBox = measure(second);
    const verticalOverlapPx = Math.min(firstBox.bottomPx, secondBox.bottomPx) - Math.max(firstBox.topPx, secondBox.topPx);
    const smallerHeightPx = Math.min(firstBox.bottomPx - firstBox.topPx, secondBox.bottomPx - secondBox.topPx);
    const horizontalOverlapPx = Math.min(firstBox.rightPx, secondBox.rightPx) - Math.max(firstBox.leftPx, secondBox.leftPx);
    const smallerWidthPx = Math.min(firstBox.rightPx - firstBox.leftPx, secondBox.rightPx - secondBox.leftPx);
    return verticalOverlapPx > smallerHeightPx * 0.5 && horizontalOverlapPx < smallerWidthPx * 0.5;
  };
  const stacksVertically = (blocks: Element[]): boolean =>
    blocks.every((block, index) => blocks.slice(0, index).every((earlierBlock) => !areSideBySide(earlierBlock, block)));
  const isProseContainer = (blocks: Element[]): boolean =>
    blocks.filter((block) => PROSE_TAG_PATTERN.test(block.tagName)).length >= blocks.length * 0.6;
  /** Article-style content: start a new block at every heading (H1–H3, or H4–H6 when the page uses no higher ones). */
  const splitProseByHeadings = (elements: Element[]): SectionBlock[] => {
    const hasHighHeadings = elements.some((element) => /^H[1-3]$/.test(element.tagName));
    const headingPattern = hasHighHeadings ? /^H[1-3]$/ : /^H[1-6]$/;
    const groups: Element[][] = [];
    for (const element of elements) {
      const currentGroup = groups[groups.length - 1];
      if (!currentGroup || headingPattern.test(element.tagName)) groups.push([element]);
      else currentGroup.push(element);
    }
    const blocks: SectionBlock[] = [];
    for (const group of groups) {
      const block = toBlock(group);
      const previousBlock = blocks[blocks.length - 1];
      if (previousBlock && blockHeightPx(block) < MIN_BLOCK_HEIGHT_PX) {
        previousBlock.elements.push(...group);
        previousBlock.bottomPx = Math.max(previousBlock.bottomPx, block.bottomPx);
      } else {
        blocks.push(block);
      }
    }
    return blocks;
  };
  const unwrapSingleChildChain = (element: Element): { innerContainer: Element; children: Element[] } => {
    let innerContainer = element;
    let children = flowChildrenOf(innerContainer);
    for (let unwrapDepth = 0; children.length === 1 && children[0] && unwrapDepth < MAX_SPLIT_DEPTH; unwrapDepth++) {
      innerContainer = children[0];
      children = flowChildrenOf(innerContainer);
    }
    return { innerContainer, children };
  };
  const splitIntoBlocks = (container: Element, depth: number): SectionBlock[] => {
    const childElements = flowChildrenOf(container);
    if (depth > MAX_SPLIT_DEPTH || childElements.length === 0) return [toBlock([container])];
    const onlyChild = childElements[0];
    if (childElements.length === 1 && onlyChild) {
      const isCompleteSection = onlyChild.matches(SEMANTIC_SECTION_SELECTOR) && heightOf(onlyChild) <= MAX_UNSPLIT_SEMANTIC_SECTION_HEIGHT_PX;
      return isCompleteSection ? [toBlock([onlyChild])] : splitIntoBlocks(onlyChild, depth + 1);
    }
    if (!stacksVertically(childElements)) return [toBlock([container])]; // columns / row layout = one section
    if (isProseContainer(childElements)) return splitProseByHeadings(renderedChildrenOf(container));
    return childElements.flatMap((child) => {
      const maxUnsplitHeightPx = child.matches(SEMANTIC_SECTION_SELECTOR)
        ? MAX_UNSPLIT_SEMANTIC_SECTION_HEIGHT_PX
        : MAX_UNSPLIT_BLOCK_HEIGHT_PX;
      if (heightOf(child) <= maxUnsplitHeightPx) return [toBlock([child])];
      const { innerContainer, children: innerChildren } = unwrapSingleChildChain(child);
      if (innerChildren.length < 2 || !stacksVertically(innerChildren)) return [toBlock([child])];
      return isProseContainer(innerChildren)
        ? splitProseByHeadings(renderedChildrenOf(innerContainer))
        : splitIntoBlocks(innerContainer, depth + 1);
    });
  };

  const queryAllInBlock = (block: SectionBlock, selector: string): Element[] =>
    block.elements.flatMap((element) => {
      let matches: Element[] = [];
      try {
        matches = Array.from(element.querySelectorAll(selector));
        if (element.matches(selector)) matches.unshift(element);
      } catch {
        matches = [];
      }
      return matches;
    });
  const blockText = (block: SectionBlock): string => cleanText(block.elements.map(visibleText).join(' '));
  const isSiteHeaderBlock = (block: SectionBlock): boolean => {
    const firstElement = block.elements[0];
    if (!firstElement || block.elements.length > 1) return false;
    if (firstElement.tagName === 'HEADER' || firstElement.getAttribute('role') === 'banner') return true;
    return !!firstElement.querySelector('nav, [class*="menu" i]') && blockHeightPx(block) < 200 && !firstElement.querySelector('h1');
  };

  const sectionBlocks = splitIntoBlocks(document.body ?? document.documentElement, 0)
    .filter((block) => blockHeightPx(block) >= MIN_BLOCK_HEIGHT_PX)
    .sort((first, second) => first.topPx - second.topPx);

  const keywordEntries = Object.entries(input.sectionKeywords);
  const sectionTypePriority = keywordEntries.map(([sectionType]) => sectionType);
  /** First section type (in priority order) whose keywords appear in the text. */
  const matchSectionKeywords = (haystack: string): string | null => {
    const normalizedHaystack = lowerCase(haystack);
    for (const [sectionType, keywords] of keywordEntries) {
      if (keywords.some((keyword) => normalizedHaystack.includes(lowerCase(keyword)))) return sectionType;
    }
    return null;
  };
  const PRICE_PATTERN = /(?:₪\s*\d[\d,.]*|\d[\d,.]*\s*(?:₪|ש"ח|ש״ח|שח|שקל))/g;
  const COPYRIGHT_PATTERN = /©|כל הזכויות שמורות|all rights reserved/i;
  const HEADING_SCORE_POINTS = 6;
  const SECONDARY_HEADING_SCORE_POINTS = 3;
  const ATTRIBUTE_SCORE_POINTS = 3;
  const MIN_SECTION_SCORE = 3;

  /** Scores one block per section type from headings, id/class names and structural cues. */
  const scoreBlock = (block: SectionBlock, headingTexts: string[]): Record<string, number> => {
    const scores: Record<string, number> = {};
    const addScore = (sectionType: string, points: number): void => {
      scores[sectionType] = (scores[sectionType] ?? 0) + points;
    };
    headingTexts.forEach((headingText, headingIndex) => {
      const matchedType = matchSectionKeywords(headingText);
      if (matchedType) addScore(matchedType, headingIndex === 0 ? HEADING_SCORE_POINTS : SECONDARY_HEADING_SCORE_POINTS);
    });
    const attributeTexts = block.elements.flatMap((element) => [
      `${element.id} ${element.getAttribute('class') ?? ''} ${element.getAttribute('aria-label') ?? ''}`,
      ...Array.from(element.children)
        .slice(0, 3)
        .map((child) => `${child.id} ${child.getAttribute('class') ?? ''}`),
    ]);
    const attributeMatch = matchSectionKeywords(attributeTexts.join(' '));
    if (attributeMatch) addScore(attributeMatch, ATTRIBUTE_SCORE_POINTS);

    const text = blockText(block);
    const count = (selector: string): number => queryAllInBlock(block, selector).length;
    const visibleImageCount = queryAllInBlock(block, 'img').filter(isVisible).length;

    // Reviews: star glyphs / rating widgets / testimonial markup / quotes
    const starGlyphCount = (text.match(/[★⭐✭✩☆]/g) ?? []).length;
    if (starGlyphCount >= 3) addScore('Reviews', 5);
    if (count('[class*="star" i], [class*="rating" i], [aria-label*="star" i], [aria-label*="כוכב"]') >= 3) addScore('Reviews', 4);
    if (count('[class*="review" i], [class*="testimonial" i], [class*="trustindex" i], [class*="elfsight" i], blockquote') >= 2) addScore('Reviews', 4);

    // ServicesPricing: distinct ₪ amounts / price classes
    const distinctPriceCount = new Set(text.match(PRICE_PATTERN) ?? []).size;
    if (distinctPriceCount >= 2) addScore('ServicesPricing', 5);
    if (distinctPriceCount >= 1 && count('[class*="price" i], [class*="pricing" i], table') >= 1) addScore('ServicesPricing', 3);

    // Gallery: grids of images with little text, lightbox/gallery markup, many <figure>
    if (visibleImageCount >= 6 && text.length / visibleImageCount < 160) addScore('Gallery', 5);
    if (count('[class*="gallery" i], [class*="lightbox" i], [data-hook*="gallery" i]') >= 1) addScore('Gallery', 4);
    if (count('figure') >= 6) addScore('Gallery', 4);
    if (visibleImageCount >= 4 && count('[class*="swiper" i], [class*="carousel" i], [class*="slider" i]') >= 1) addScore('Gallery', 3);

    // Faq: native/aria accordions, question headings, FAQPage markup
    if (count('details') >= 2) addScore('Faq', 6);
    if (count('[aria-expanded]') >= 3) addScore('Faq', 5);
    if (count('[class*="accordion" i], [class*="faq" i]') >= 1) addScore('Faq', 4);
    if (count('[itemtype*="FAQPage"]') >= 1) addScore('Faq', 6);
    const questionHeadingCount = queryAllInBlock(block, 'h2, h3, h4, h5, summary, button').filter((element) =>
      /\?$/.test(visibleText(element)),
    ).length;
    if (questionHeadingCount >= 3) addScore('Faq', 5);

    // ContactMap: lead form, map embed, map/navigation links
    const leadFormCount = queryAllInBlock(block, 'form').filter(
      (form) => Array.from(form.querySelectorAll('input, textarea')).filter(isFieldElement).filter(isVisible).length >= 2,
    ).length;
    if (leadFormCount >= 1) addScore('ContactMap', 4);
    if (count('iframe[src*="google.com/maps"], iframe[src*="maps.google"], iframe[src*="waze.com"]') >= 1) addScore('ContactMap', 5);
    if (queryAllInBlock(block, 'a[href]').some((anchor) => MAP_LINK_PATTERN.test(anchor.getAttribute('href') ?? ''))) addScore('ContactMap', 3);

    // ServiceAreas: many distinct city names
    const mentionedCityCount = input.cityNames.filter((city) => text.includes(city)).length;
    if (mentionedCityCount >= input.minCityMentionCount) addScore('ServiceAreas', 5);

    // About: self-description vocabulary near the top of the block
    if (/אודות|הסיפור שלנו|מי אנחנו|שנות ניסיון|ותק/.test(text.slice(0, 300))) addScore('About', 2);
    return scores;
  };

  const sections: DomExtraction['sections'] = [];
  const sectionBlocksByType = new Map<string, SectionBlock[]>();
  let hasAssignedHero = false;
  sectionBlocks.forEach((block, blockIndex) => {
    if (isSiteHeaderBlock(block)) return;
    const heightPx = Math.round(blockHeightPx(block));
    const topOffsetPx = Math.round(block.topPx);
    const headingTexts = queryAllInBlock(block, 'h1, h2, h3')
      .map((heading) => visibleText(heading).slice(0, 120))
      .filter(Boolean)
      .slice(0, 3);
    // A short title element just above the block ("<h2>השירותים שלנו</h2>" then a card grid) belongs to that block,
    // but is thinner than MIN_BLOCK_HEIGHT_PX and was therefore not part of it.
    const precedingSibling = block.elements[0]?.previousElementSibling ?? null;
    if (precedingSibling && /^H[1-4]$/.test(precedingSibling.tagName) && heightOf(precedingSibling) < MIN_BLOCK_HEIGHT_PX) {
      const precedingHeadingText = visibleText(precedingSibling).slice(0, 120);
      if (precedingHeadingText) headingTexts.unshift(precedingHeadingText);
    }
    const headingText = headingTexts[0] ?? null;

    let sectionType = 'Unknown';
    const isFooterBlock =
      block.elements.some(
        (element) =>
          element.tagName === 'FOOTER' ||
          element.getAttribute('role') === 'contentinfo' ||
          element.getAttribute('data-elementor-type') === 'footer' ||
          !!element.closest('footer'),
      ) ||
      (blockIndex === sectionBlocks.length - 1 && COPYRIGHT_PATTERN.test(blockText(block).slice(-400)) && blockText(block).length < 2500);
    if (isFooterBlock) {
      sectionType = 'Footer';
    } else if (
      !hasAssignedHero &&
      topOffsetPx < viewportHeightPx &&
      heightPx >= MIN_HERO_HEIGHT_PX &&
      (queryAllInBlock(block, 'h1').length > 0 || topOffsetPx < viewportHeightPx / 2)
    ) {
      sectionType = 'Hero';
      hasAssignedHero = true;
    } else {
      const scores = scoreBlock(block, headingTexts);
      let bestScore = MIN_SECTION_SCORE - 1;
      for (const candidateType of sectionTypePriority) {
        const candidateScore = scores[candidateType] ?? 0;
        if (candidateScore > bestScore) {
          bestScore = candidateScore;
          sectionType = candidateType;
        }
      }
    }

    const previousSection = sections[sections.length - 1];
    sectionBlocksByType.set(sectionType, [...(sectionBlocksByType.get(sectionType) ?? []), block]);
    const isThinUnclassifiedStrip = sectionType === 'Unknown' && heightPx < MAX_NOISE_SECTION_HEIGHT_PX;
    if (isThinUnclassifiedStrip && !previousSection) return; // a promo/announcement bar above the hero is not a section
    if (previousSection && (previousSection.sectionType === sectionType || isThinUnclassifiedStrip)) {
      previousSection.heightPx += heightPx; // tickers, dividers and consecutive same-type bands extend the previous section
      return;
    }
    sections.push({
      sectionType: sectionType as DomExtraction['sections'][number]['sectionType'],
      headingText,
      topOffsetPx,
      heightPx,
    });
  });

  // ----- Features & tech stack -----
  const generator = lowerCase(document.querySelector('meta[name="generator" i]')?.getAttribute('content') ?? '');
  let cmsPlatform: DomExtraction['features']['cmsPlatform'] = 'Custom';
  if (generator.includes('wix') || htmlSignature.includes('static.wixstatic.com') || htmlSignature.includes('static.parastorage.com')) cmsPlatform = 'Wix';
  else if (generator.includes('elementor') || htmlSignature.includes('elementor-')) cmsPlatform = 'ElementorWordPress';
  else if (generator.includes('wordpress') || htmlSignature.includes('/wp-content/')) cmsPlatform = 'WordPress';
  else if (generator.includes('webflow') || document.documentElement.hasAttribute('data-wf-site')) cmsPlatform = 'Webflow';
  else if (htmlSignature.includes('cdn.shopify.com') || generator.includes('shopify')) cmsPlatform = 'Shopify';

  const matchSignatures = (signatures: Record<string, readonly string[]>): string[] =>
    Object.entries(signatures)
      .filter(([, patterns]) => patterns.some((pattern) => htmlSignature.includes(lowerCase(pattern))))
      .map(([name]) => name);

  // Accessibility: vendor signatures first, then a generic detector for custom floating "נגישות" triggers.
  const accessibilityWidgets = matchSignatures(input.accessibilityWidgetSignatures);
  if (accessibilityWidgets.length === 0) {
    const STATEMENT_LINK_PATTERN = /הצהרת|statement|תקנון|מדיניות/i;
    // Candidates are found by attribute, not by walking a capped list of all elements (big pages exceed any cap).
    const accessibilityAttributeSelector = accessibilityTerms
      .flatMap((term) => ['aria-label', 'title', 'class', 'id', 'alt'].map((attribute) => `[${attribute}*="${term}" i]`))
      .join(', ');
    // A pinned container whose own text/attributes speak of accessibility (e.g. an icon-font trigger or an "תפריט נגישות" panel).
    const hasAccessibilityFloatingRoot = floatingRoots.some((root) => {
      const rootText = visibleText(root);
      if (STATEMENT_LINK_PATTERN.test(rootText)) return false;
      const haystack = lowerCase(`${rootText} ${root.getAttribute('aria-label') ?? ''} ${root.id} ${root.getAttribute('class') ?? ''}`);
      return accessibilityTerms.some((term) => haystack.includes(term));
    });
    const hasGenericTrigger = hasAccessibilityFloatingRoot || [
      ...Array.from(document.querySelectorAll(accessibilityAttributeSelector)),
      ...Array.from(document.querySelectorAll('a, button, [role="button"]')),
    ]
      .some((element) => {
        const label = visibleText(element);
        if (label.length > 40 || STATEMENT_LINK_PATTERN.test(label)) return false;
        const rect = element.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0 || rect.width > 200 || rect.height > 200) return false;
        if (!hasAccessibilityVocabulary(element, label)) return false;
        const hasNoRealLabel = label.length <= 3;
        return isPinnedOrInsidePinned(element) || hasNoRealLabel;
      });
    if (hasGenericTrigger) accessibilityWidgets.push(input.genericAccessibilityTriggerName);
  }

  const iframeHosts = Array.from(document.querySelectorAll('iframe[src]'))
    .map((iframe) => {
      try {
        return new URL(iframe.getAttribute('src') ?? '', location.href).hostname.replace(/^www\./, '');
      } catch {
        return '';
      }
    })
    .filter((host) => host && host !== location.hostname.replace(/^www\./, ''));

  const galleryImages = new Set<Element>();
  document
    .querySelectorAll(
      '[class*="gallery" i] img, [class*="swiper" i] img, [class*="carousel" i] img, [class*="slider" i] img, [class*="lightbox" i] img, [data-hook*="gallery" i] img, [class*="portfolio" i] img',
    )
    .forEach((image) => galleryImages.add(image));
  (sectionBlocksByType.get('Gallery') ?? []).forEach((block) => queryAllInBlock(block, 'img').forEach((image) => galleryImages.add(image)));

  // Pricing: ≥N distinct ₪ amounts in page content (headers, footers, fixed bars and thin promo strips excluded) or a pricing heading.
  const contentText = sectionBlocks
    .filter((block) => !isSiteHeaderBlock(block))
    .filter((block) => !block.elements.some((element) => element.tagName === 'FOOTER' || !!element.closest('footer') || isPinnedOrInsidePinned(element)))
    .filter((block) => blockHeightPx(block) >= MAX_NOISE_SECTION_HEIGHT_PX)
    .map(blockText)
    .join(' ');
  const distinctPriceCount = new Set(contentText.match(PRICE_PATTERN) ?? []).size;
  const hasPricingHeading = Array.from(document.querySelectorAll('h1, h2, h3, h4')).some((heading) =>
    input.priceHeadingKeywords.some((keyword) => visibleText(heading).includes(keyword)),
  );

  const hasMapEmbed = !!document.querySelector('iframe[src*="google.com/maps"], iframe[src*="maps.google"], iframe[src*="waze.com"]');
  const features = {
    cmsPlatform,
    bookingSystems: matchSignatures(input.bookingSignatures),
    thirdPartyIframeHosts: unique(iframeHosts),
    accessibilityWidgets,
    galleryImageCount: galleryImages.size,
    totalImageCount: document.querySelectorAll('img').length,
    formCount: forms.length,
    forms,
    hasVisiblePricing: distinctPriceCount >= input.minDistinctPriceCount || hasPricingHeading,
    hasMapEmbed,
    hasFaq:
      sections.some((section) => section.sectionType === 'Faq') ||
      schemaTypes.includes('FAQPage') ||
      /שאלות נפוצות|שאלות ותשובות/.test(bodyText),
  };

  // ----- Above the fold -----
  const heroMediaElements = Array.from(document.querySelectorAll('img, video, picture, canvas, iframe[src*="youtube"], iframe[src*="vimeo"]'));
  const isLargeMedia = (element: Element): boolean => {
    const rect = element.getBoundingClientRect();
    return rect.width >= window.innerWidth * 0.5 && rect.height >= 150;
  };
  const hasBackgroundHero = allElements.some((element) => {
    if (absoluteTopPx(element) >= viewportHeightPx) return false;
    if (!isLargeMedia(element)) return false;
    return getComputedStyle(element).backgroundImage.includes('url(');
  });
  const aboveFold = {
    viewportHeightPx,
    hasH1AboveFold: h1Elements.some(isAboveTheFold),
    hasClickToCallAboveFold: telAnchors.some(isAboveTheFold),
    hasWhatsappAboveFold: whatsappAnchors.some(isAboveTheFold),
    hasLeadFormAboveFold: forms.some((form) => form.isLeadForm && form.isAboveTheFold),
    hasHeroMediaAboveFold: hasBackgroundHero || heroMediaElements.some((element) => isAboveTheFold(element) && isLargeMedia(element)),
  };

  // ----- Design tokens -----
  const bodyStyle = getComputedStyle(document.body ?? document.documentElement);
  // Many sites leave <body>/<html> transparent and paint a wrapper instead: fall back to the background that covers most of the page.
  const backgroundHeightByColor = new Map<string, number>();
  for (const block of sectionBlocks) {
    const firstElement = block.elements[0];
    const blockBackground = firstElement ? effectiveBackgroundOf(firstElement) : null;
    if (blockBackground) backgroundHeightByColor.set(blockBackground, (backgroundHeightByColor.get(blockBackground) ?? 0) + blockHeightPx(block));
  }
  let dominantSectionBackground: string | null = null;
  let dominantBackgroundHeightPx = 0;
  backgroundHeightByColor.forEach((heightPx, color) => {
    if (heightPx > dominantBackgroundHeightPx) {
      dominantSectionBackground = color;
      dominantBackgroundHeightPx = heightPx;
    }
  });
  const bodyBackgroundColor =
    toHexColor(bodyStyle.backgroundColor) ??
    toHexColor(getComputedStyle(document.documentElement).backgroundColor) ??
    dominantSectionBackground ??
    '#ffffff';
  const cardSurfaceColors = allElements
    .filter((element) => {
      const style = getComputedStyle(element);
      const rect = element.getBoundingClientRect();
      const looksLikeCard =
        /card|box|item|tile|service/i.test(element.getAttribute('class') ?? '') ||
        (style.boxShadow !== 'none' && parseFloat(style.borderRadius) > 0);
      return looksLikeCard && rect.width >= 120 && rect.height >= 80 && rect.width < window.innerWidth * 1.01;
    })
    .map((element) => toHexColor(getComputedStyle(element).backgroundColor))
    .filter((color) => color !== null && color !== bodyBackgroundColor);
  const textColorSamples: string[] = [];
  document.querySelectorAll('p, li').forEach((element) => {
    if (!isVisible(element) || closestWithinBody(element, `${MENU_SELECTOR}, footer, header`)) return;
    const color = toHexColor(getComputedStyle(element).color);
    const weight = Math.min(10, Math.ceil(cleanText(element.textContent).length / 40));
    if (color) for (let index = 0; index < weight; index++) textColorSamples.push(color);
  });
  // Brand CTA color: WhatsApp green and e-mail links are third-party colors, so they are not sampled.
  const brandCtas = callsToAction.filter((cta) => cta.ctaKind !== 'Whatsapp' && cta.ctaKind !== 'Email');
  const ctaBackgroundColors = [
    ...brandCtas.filter((cta) => cta.isAboveTheFold).map((cta) => cta.backgroundColor),
    ...brandCtas.map((cta) => cta.backgroundColor),
  ].filter((color) => color !== null && color !== bodyBackgroundColor);

  const headingFontFamilies = unique(
    Array.from(document.querySelectorAll('h1, h2, h3')).map((element) => primaryFontFamily(getComputedStyle(element).fontFamily)).filter(Boolean),
  );
  const bodyFontFamilies = unique(
    [document.body ?? document.documentElement, ...Array.from(document.querySelectorAll('p, li'))]
      .slice(0, 200)
      .map((element) => primaryFontFamily(getComputedStyle(element).fontFamily))
      .filter(Boolean),
  );
  const designTokens = {
    bodyBackgroundColor,
    cardSurfaceColor: pickMostFrequent(cardSurfaceColors),
    primaryTextColor: pickMostFrequent(textColorSamples) ?? toHexColor(bodyStyle.color),
    primaryCtaBackgroundColor: pickMostFrequent(ctaBackgroundColors),
    headingFontFamilies,
    bodyFontFamilies,
    fontFamilies: unique([...headingFontFamilies, ...bodyFontFamilies]),
  };

  // ----- Navigation anchors (resolved to absolute; filtered to internal in Node) -----
  const navigationAnchors = Array.from(document.querySelectorAll('nav a[href], header a[href], [role="navigation"] a[href]'))
    .map((anchor) => ({ text: cleanText(anchor.textContent || anchor.getAttribute('aria-label')), href: absoluteHref(anchor) ?? '' }))
    .filter((anchor) => anchor.text && anchor.href);

  return {
    seo,
    aboveFold,
    sections,
    callsToAction,
    floatingElements,
    contacts,
    features,
    designTokens,
    pageHeightPx: Math.round(document.documentElement.scrollHeight),
    navigationAnchors,
  };
}

// ---------------------------------------------------------------------------
// Page orchestration
// ---------------------------------------------------------------------------

async function createContext(browser: Browser, variant: 'mobile' | 'desktop'): Promise<BrowserContext> {
  const isMobile = variant === 'mobile';
  const viewport = isMobile ? MOBILE_VIEWPORT : DESKTOP_VIEWPORT;
  const context = await browser.newContext({
    viewport: { width: viewport.widthPx, height: viewport.heightPx },
    userAgent: isMobile ? MOBILE_USER_AGENT : DESKTOP_USER_AGENT,
    isMobile,
    hasTouch: isMobile,
    deviceScaleFactor: 1,
    locale: BROWSER_LOCALE,
    timezoneId: BROWSER_TIMEZONE_ID,
    extraHTTPHeaders: { 'Accept-Language': 'he-IL,he;q=0.9,en-US;q=0.7,en;q=0.6' },
    ignoreHTTPSErrors: true,
  });
  await context.addInitScript({ content: ESBUILD_NAME_SHIM_SCRIPT });
  context.setDefaultTimeout(NAVIGATION_TIMEOUT_MS);
  return context;
}

async function openPage(context: BrowserContext, websiteUri: string): Promise<Page> {
  const page = await context.newPage();
  const response = await page.goto(websiteUri, { waitUntil: 'domcontentloaded', timeout: NAVIGATION_TIMEOUT_MS });
  const httpStatus = response?.status() ?? 0;
  if ([401, 403, 429, 503].includes(httpStatus)) {
    throw new ScrapeError('BLOCKED_ACCESS', `HTTP ${httpStatus} at ${websiteUri}`);
  }
  if (httpStatus >= 400) throw new ScrapeError('NAVIGATION_ERROR', `HTTP ${httpStatus} at ${websiteUri}`);

  await page.waitForLoadState('load', { timeout: NETWORK_IDLE_TIMEOUT_MS }).catch(() => undefined);
  const pageTitle = await page.title().catch(() => '');
  if (/just a moment|attention required|access denied|captcha/i.test(pageTitle)) {
    throw new ScrapeError('BLOCKED_ACCESS', `bot challenge detected ("${pageTitle}")`);
  }
  return page;
}

/**
 * Clears consent bars and popups so they do not cover the screenshots: declines non-essential cookies when the
 * banner offers that, otherwise closes it, and hides whatever is still covering the page.
 */
async function dismissConsentBanners(page: Page): Promise<void> {
  const overlayClearInput: OverlayClearInput = {
    rejectTexts: CONSENT_REJECT_TEXTS,
    closeTexts: POPUP_CLOSE_TEXTS,
    acceptTexts: CONSENT_ACCEPT_TEXTS,
    rejectSelectors: CONSENT_REJECT_SELECTORS,
    closeSelectors: POPUP_CLOSE_SELECTORS,
    acceptSelectors: CONSENT_ACCEPT_SELECTORS,
    consentKeywords: CONSENT_CONTAINER_KEYWORDS,
    popupKeywords: POPUP_CONTAINER_KEYWORDS,
    shouldHideRemaining: true,
  };
  // No keyboard input here: accessibility widgets (e.g. Enable) open their panel on any key press.
  const overlayClearResult = await page.evaluate(clearOverlaysInPage, overlayClearInput).catch(() => null);
  if (overlayClearResult && (overlayClearResult.clickedCount > 0 || overlayClearResult.hiddenCount > 0)) {
    await delay(POPUP_DISMISS_DELAY_MS);
  }
}

async function setChatWidgetsHidden(page: Page, isHidden: boolean): Promise<void> {
  const visibilityInput: ChatWidgetVisibilityInput = { selectors: CHAT_WIDGET_SELECTORS, isHidden };
  await page.evaluate(setChatWidgetVisibilityInPage, visibilityInput).catch(() => undefined);
}

async function waitForDomSettled(page: Page): Promise<void> {
  const settleInput: DomSettleInput = { quietPeriodMs: DOM_SETTLE_QUIET_PERIOD_MS, maxWaitMs: DOM_SETTLE_MAX_WAIT_MS };
  await page.evaluate(waitForDomSettledInPage, settleInput).catch(() => undefined);
}

async function autoScroll(page: Page): Promise<void> {
  const autoScrollInput: AutoScrollInput = {
    scrollStepPx: SCROLL_STEP_PX,
    scrollStepDelayMs: SCROLL_STEP_DELAY_MS,
    maxScrollStepCount: MAX_SCROLL_STEP_COUNT,
  };
  await page.evaluate(autoScrollInPage, autoScrollInput);
  await page.waitForLoadState('networkidle', { timeout: POST_SCROLL_NETWORK_IDLE_TIMEOUT_MS }).catch(() => undefined);
  await page.evaluate(() => window.scrollTo({ top: 0, left: 0, behavior: 'instant' }));
  await delay(SCROLL_STEP_DELAY_MS * 2);
}

function buildDomExtractorInput(): DomExtractorInput {
  return {
    viewportHeightPx: MOBILE_VIEWPORT.heightPx,
    sectionKeywords: SECTION_KEYWORDS,
    priceHeadingKeywords: PRICE_HEADING_KEYWORDS,
    minDistinctPriceCount: MIN_DISTINCT_PRICE_COUNT,
    cityNames: ISRAELI_CITY_NAMES,
    minCityMentionCount: MIN_CITY_MENTION_COUNT,
    bookingSignatures: BOOKING_SIGNATURES,
    accessibilityWidgetSignatures: ACCESSIBILITY_WIDGET_SIGNATURES,
    accessibilityTriggerTerms: ACCESSIBILITY_TRIGGER_TERMS,
    genericAccessibilityTriggerName: GENERIC_ACCESSIBILITY_TRIGGER_NAME,
    formSubmitTexts: FORM_SUBMIT_TEXTS,
    nonConversionCtaTerms: NON_CONVERSION_CTA_TERMS,
    socialHostFragments: SOCIAL_HOST_FRAGMENTS,
    ctaBookingTerms: CTA_BOOKING_TERMS,
    ctaQuoteTerms: CTA_QUOTE_TERMS,
  };
}

/**
 * Waits for the DOM to settle, then extracts. A late client-side redirect can swap the document mid-evaluate
 * ("Execution context was destroyed") and a slow SPA can still be hydrating, so a page that looks implausibly
 * flat (very tall but almost no sections) is re-extracted once after a longer wait; the richer result wins.
 */
async function extractDomWithRetry(page: Page): Promise<DomExtraction> {
  const domExtractorInput = buildDomExtractorInput();
  const extractOnce = async (): Promise<DomExtraction> => {
    await page.waitForLoadState('domcontentloaded');
    await waitForDomSettled(page);
    return DomExtraction.parse(await page.evaluate(extractDomInPage, domExtractorInput));
  };

  let firstExtraction: DomExtraction;
  try {
    firstExtraction = await extractOnce();
  } catch (error) {
    logError(`[${new URL(page.url()).hostname}] DOM extraction retry after: ${classifyError(error).errorMessage}`);
    firstExtraction = await extractOnce();
  }

  const isPageTallEnough = (firstExtraction.pageHeightPx ?? 0) > MOBILE_VIEWPORT.heightPx * SECTION_CHECK_MIN_PAGE_HEIGHT_VIEWPORTS;
  if (!isPageTallEnough || firstExtraction.sections.length >= MIN_RELIABLE_SECTION_COUNT) return firstExtraction;

  await page.evaluate(() => window.scrollTo({ top: 0, left: 0, behavior: 'instant' })).catch(() => undefined);
  await delay(DOM_SETTLE_QUIET_PERIOD_MS * 2);
  try {
    const secondExtraction = await extractOnce();
    return secondExtraction.sections.length > firstExtraction.sections.length ? secondExtraction : firstExtraction;
  } catch {
    return firstExtraction;
  }
}

async function performScrape(
  browser: Browser,
  target: BusinessTarget,
  openContexts: BrowserContext[],
  abortState: ScrapeAbortState,
): Promise<SiteAnalysis> {
  const startedAtMs = Date.now();
  const targetOutputDir = getTargetOutputDir(target);
  await mkdir(targetOutputDir, { recursive: true });

  const mobileFoldPath = path.join(targetOutputDir, 'mobile_fold.png');
  const mobileFullPath = path.join(targetOutputDir, 'mobile_full.png');
  const desktopFoldPath = path.join(targetOutputDir, 'desktop_fold.png');

  // --- Mobile pass: screenshots + deep DOM extraction ---
  const mobileContext = await createContext(browser, 'mobile');
  openContexts.push(mobileContext);
  const mobilePage = await openPage(mobileContext, target.websiteUri);
  const finalUrl = mobilePage.url();
  const sitemapPromise = extractSitemap(new URL(finalUrl).origin, mobileContext.request);
  sitemapPromise.catch(() => undefined);

  await delay(CONSENT_BANNER_APPEAR_DELAY_MS);
  throwIfAborted(abortState);
  await dismissConsentBanners(mobilePage);
  await setChatWidgetsHidden(mobilePage, true);
  await mobilePage.screenshot({ path: mobileFoldPath, fullPage: false });
  await autoScroll(mobilePage);
  await dismissConsentBanners(mobilePage);
  await mobilePage.screenshot({ path: mobileFullPath, fullPage: true });
  await setChatWidgetsHidden(mobilePage, false); // chat launchers are part of the analysed DOM
  throwIfAborted(abortState);

  const domExtraction = await extractDomWithRetry(mobilePage);
  const sitemapInfo = await sitemapPromise; // must finish before the context (and its request client) is closed
  await mobileContext.close();
  throwIfAborted(abortState);

  // --- Desktop pass: fold screenshot only ---
  let desktopScreenshotPath: string | null = null;
  try {
    const desktopContext = await createContext(browser, 'desktop');
    openContexts.push(desktopContext);
    const desktopPage = await openPage(desktopContext, finalUrl);
    await delay(CONSENT_BANNER_APPEAR_DELAY_MS);
    await dismissConsentBanners(desktopPage);
    await setChatWidgetsHidden(desktopPage, true);
    await desktopPage.screenshot({ path: desktopFoldPath, fullPage: false });
    desktopScreenshotPath = toOutputRelativePath(desktopFoldPath);
    await desktopContext.close();
  } catch (error) {
    throwIfAborted(abortState); // a timed-out attempt reports its timeout once, not a follow-up "page closed" error
    logError(`[${target.normalizedDomain}] desktop capture skipped: ${classifyError(error).errorMessage}`);
  }
  throwIfAborted(abortState);

  const { navigationAnchors, ...domFields } = domExtraction;
  const siteAnalysis = SiteAnalysis.parse({
    target,
    finalUrl,
    scrapedAt: new Date().toISOString(),
    scrapeDurationMs: Date.now() - startedAtMs,
    ...domFields,
    navigation: buildNavigationInfo(navigationAnchors, finalUrl),
    sitemap: sitemapInfo,
    screenshots: {
      mobileFold: toOutputRelativePath(mobileFoldPath),
      mobileFull: toOutputRelativePath(mobileFullPath),
      desktopFold: desktopScreenshotPath,
    },
  });

  throwIfAborted(abortState); // last gate: a timed-out attempt must never leave an analysis.json behind
  await writeFile(path.join(targetOutputDir, ANALYSIS_FILE_NAME), JSON.stringify(siteAnalysis, null, 2), 'utf8');
  return siteAnalysis;
}

/** Runs one attempt with a hard timeout; always disposes its contexts and fences off late writes. */
async function runScrapeAttempt(browser: Browser, target: BusinessTarget): Promise<SiteAnalysis> {
  const openContexts: BrowserContext[] = [];
  const abortState: ScrapeAbortState = { isAborted: false };
  let timeoutHandle: NodeJS.Timeout | undefined;
  const timeoutPromise = new Promise<never>((_, reject) => {
    timeoutHandle = setTimeout(() => {
      abortState.isAborted = true;
      reject(new ScrapeError('TIMEOUT_ERROR', `exceeded scrapeTimeoutMs=${SCRAPE_TIMEOUT_MS}`));
    }, SCRAPE_TIMEOUT_MS);
  });
  const scrapePromise = performScrape(browser, target, openContexts, abortState);
  scrapePromise.catch(() => undefined); // avoid unhandled rejection once the timeout wins

  try {
    return await Promise.race([scrapePromise, timeoutPromise]);
  } finally {
    clearTimeout(timeoutHandle);
    await Promise.allSettled(openContexts.map((context) => context.close()));
  }
}

/** Slow first loads are common under parallel scraping, so a timed-out site gets SCRAPE_MAX_RETRY_COUNT more attempts. */
async function scrapeTarget(browser: Browser, target: BusinessTarget): Promise<{ siteAnalysis: SiteAnalysis; attemptCount: number }> {
  for (let attemptNumber = 1; ; attemptNumber++) {
    try {
      return { siteAnalysis: await runScrapeAttempt(browser, target), attemptCount: attemptNumber };
    } catch (error) {
      const isRetryable = classifyError(error).errorCode === 'TIMEOUT_ERROR';
      if (!isRetryable || attemptNumber > SCRAPE_MAX_RETRY_COUNT) {
        if (error instanceof Error) (error as Error & { attemptCount?: number }).attemptCount = attemptNumber;
        throw error;
      }
      logInfo(`[${target.normalizedDomain}] attempt ${attemptNumber} timed out — retrying`);
    }
  }
}

// ---------------------------------------------------------------------------
// Scrape log & error log
// ---------------------------------------------------------------------------

/** Existing log entries by domain, so that a partial run (--domain / --category) never erases other sites' status. */
async function readExistingScrapeLog(): Promise<Map<string, ScrapeLogEntry>> {
  try {
    const parsedEntries = ScrapeLogEntrySchema.array().parse(JSON.parse(await readFile(SCRAPE_LOG_FILE_PATH, 'utf8')));
    return new Map(parsedEntries.map((entry) => [entry.normalizedDomain, entry]));
  } catch {
    return new Map();
  }
}

async function appendErrorLog(entry: ScrapeLogEntry): Promise<void> {
  const logLine = `${entry.loggedAt} | ${entry.category}/${entry.normalizedDomain} | ${entry.errorCode ?? 'UNKNOWN_ERROR'} | attempts=${entry.attemptCount ?? 1} | ${entry.errorMessage ?? ''}\n`;
  await mkdir(OUTPUT_DIR, { recursive: true });
  await appendFile(ERROR_LOG_FILE_PATH, logLine, 'utf8');
}

// ---------------------------------------------------------------------------
// Runner
// ---------------------------------------------------------------------------

export interface ScrapeOptions {
  /** Re-scrape sites even if a usable analysis.json already exists. */
  shouldForceRescrape: boolean;
  /** Start from a clean slate: re-scrape everything and ignore the previous scrape log and error log. */
  isFreshRun: boolean;
  categoryFilter: string | null;
  domainFilter: string | null;
}

function parseScrapeOptions(cliArguments: string[]): ScrapeOptions {
  const readFlagValue = (flagName: string): string | null =>
    cliArguments.find((argument) => argument.startsWith(`--${flagName}=`))?.split('=')[1] ?? null;
  const isFreshRun = cliArguments.includes('--fresh');
  return {
    isFreshRun,
    shouldForceRescrape: cliArguments.includes('--force') || isFreshRun,
    categoryFilter: readFlagValue('category'),
    domainFilter: readFlagValue('domain'),
  };
}

export async function scrapeTargets(options: ScrapeOptions = parseScrapeOptions(process.argv.slice(2))): Promise<ScrapeLogEntry[]> {
  const targetsFile = TargetsFile.parse(JSON.parse(await readFile(TARGETS_FILE_PATH, 'utf8')));
  const selectedTargets = targetsFile.targets.filter(
    (target) =>
      (!options.categoryFilter || target.category === options.categoryFilter) &&
      (!options.domainFilter || target.normalizedDomain === options.domainFilter),
  );

  // A fresh run over ALL targets forgets the old log; with --category/--domain the other sites' status is kept.
  const isFullFreshRun = options.isFreshRun && !options.categoryFilter && !options.domainFilter;
  const logEntriesByDomain = isFullFreshRun ? new Map<string, ScrapeLogEntry>() : await readExistingScrapeLog();
  if (isFullFreshRun) {
    await mkdir(OUTPUT_DIR, { recursive: true });
    await writeFile(ERROR_LOG_FILE_PATH, '', 'utf8');
    logInfo('Fresh run: previous scrape log and error log are ignored.');
  }
  const updateStatus = (target: BusinessTarget, status: ScrapeStatus, extra: Partial<ScrapeLogEntry> = {}): ScrapeLogEntry => {
    const logEntry: ScrapeLogEntry = {
      normalizedDomain: target.normalizedDomain,
      category: target.category,
      status,
      loggedAt: new Date().toISOString(),
      ...extra,
    };
    logEntriesByDomain.set(target.normalizedDomain, logEntry);
    return logEntry;
  };
  const targetsToProcess: BusinessTarget[] = [];
  for (const target of selectedTargets) {
    const analysisPath = path.join(getTargetOutputDir(target), ANALYSIS_FILE_NAME);
    const previousEntry = logEntriesByDomain.get(target.normalizedDomain);
    const hasUsableAnalysis = (await doesFileExist(analysisPath)) && previousEntry?.status !== 'Failed';
    if (!options.shouldForceRescrape && hasUsableAnalysis) {
      logInfo(`SKIPPED (already analyzed) ${target.category}/${target.normalizedDomain}`);
      if (!previousEntry) updateStatus(target, 'Completed', { errorMessage: 'skipped: analysis.json already exists (use --force)' });
      continue;
    }
    updateStatus(target, 'Pending');
    targetsToProcess.push(target);
  }

  // The log is saved after every site (serialized), so a crash or Ctrl+C never loses the progress of a long run.
  let pendingLogWrite: Promise<void> = Promise.resolve();
  const persistScrapeLog = (): Promise<void> => {
    pendingLogWrite = pendingLogWrite.then(() =>
      writeFile(SCRAPE_LOG_FILE_PATH, JSON.stringify([...logEntriesByDomain.values()], null, 2), 'utf8'),
    );
    return pendingLogWrite;
  };

  logInfo(
    `Scraping ${targetsToProcess.length} of ${selectedTargets.length} selected targets (concurrency=${SCRAPE_CONCURRENCY}, timeout=${SCRAPE_TIMEOUT_MS}ms, retries=${SCRAPE_MAX_RETRY_COUNT})`,
  );
  await mkdir(OUTPUT_DIR, { recursive: true });
  if (targetsToProcess.length === 0) {
    await persistScrapeLog();
    return [...logEntriesByDomain.values()];
  }

  const browser = await chromium.launch({ headless: true, args: ['--disable-blink-features=AutomationControlled'] });
  const limit = pLimit(SCRAPE_CONCURRENCY);
  let finishedCount = 0;

  try {
    await Promise.all(
      targetsToProcess.map((target) =>
        limit(async () => {
          updateStatus(target, 'Processing');
          const startedAtMs = Date.now();
          try {
            const { attemptCount } = await scrapeTarget(browser, target);
            updateStatus(target, 'Completed', { durationMs: Date.now() - startedAtMs, attemptCount });
            logInfo(`[${++finishedCount}/${targetsToProcess.length}] ✓ ${target.category}/${target.normalizedDomain}`);
          } catch (error) {
            const { errorCode, errorMessage } = classifyError(error);
            const attemptCount = (error as { attemptCount?: number }).attemptCount;
            const failedEntry = updateStatus(target, 'Failed', {
              errorCode,
              errorMessage,
              durationMs: Date.now() - startedAtMs,
              ...(attemptCount ? { attemptCount } : {}),
            });
            await appendErrorLog(failedEntry);
            logError(`[${++finishedCount}/${targetsToProcess.length}] ✗ ${target.category}/${target.normalizedDomain} — ${errorMessage}`);
          }
          await persistScrapeLog();
        }),
      ),
    );
  } finally {
    // Bounded close: a wedged browser must never keep the process alive (the caller exits explicitly afterwards).
    await Promise.race([browser.close(), delay(BROWSER_CLOSE_TIMEOUT_MS)]).catch(() => undefined);
  }

  const logEntries = [...logEntriesByDomain.values()];
  await persistScrapeLog();
  const failedCount = logEntries.filter((entry) => entry.status === 'Failed').length;
  logInfo(`Scrape finished: ${logEntries.length - failedCount} completed, ${failedCount} failed in total. Log: ${SCRAPE_LOG_FILE_PATH}`);
  return logEntries;
}

if (isEntryModule(import.meta.url)) {
  scrapeTargets()
    .then(() => process.exit(0))
    .catch((error: unknown) => {
      logError(error instanceof Error ? error.message : String(error));
      process.exit(1);
    });
}
