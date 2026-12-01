import path from 'node:path';
import { fileURLToPath } from 'node:url';
import 'dotenv/config';

import type { SubNiche, VerticalCategory } from './schema.js';

// ---------------------------------------------------------------------------
// Paths
// ---------------------------------------------------------------------------

const PROJECT_ROOT_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

/** `SCRAPER_OUTPUT_DIR` lets tests and dry runs write somewhere other than the real `output/` folder. */
export const OUTPUT_DIR = process.env.SCRAPER_OUTPUT_DIR
  ? path.resolve(process.env.SCRAPER_OUTPUT_DIR)
  : path.join(PROJECT_ROOT_DIR, 'output');
export const TARGETS_FILE_PATH = path.join(OUTPUT_DIR, 'targets.json');
export const SUMMARY_FILE_PATH = path.join(OUTPUT_DIR, 'summary.json');
export const REPORT_FILE_PATH = path.join(OUTPUT_DIR, 'REPORT.md');
export const SCRAPE_LOG_FILE_PATH = path.join(OUTPUT_DIR, 'scrape-log.json');
export const ERROR_LOG_FILE_PATH = path.join(OUTPUT_DIR, 'error.log');
export const ANALYSIS_FILE_NAME = 'analysis.json';

// ---------------------------------------------------------------------------
// Google Places API (New)
// ---------------------------------------------------------------------------

export const PLACES_TEXT_SEARCH_ENDPOINT = 'https://places.googleapis.com/v1/places:searchText';
export const PLACES_FIELD_MASK = [
  'places.id',
  'places.displayName',
  'places.websiteUri',
  'places.rating',
  'places.userRatingCount',
  'places.formattedAddress',
  'nextPageToken',
].join(',');
export const PLACES_LANGUAGE_CODE = 'he';
export const PLACES_REGION_CODE = 'IL';
export const PLACES_PAGE_SIZE = 20;
export const PLACES_MAX_PAGES_PER_QUERY = 2;
export const PLACES_REQUEST_DELAY_MS = 250;
export const PLACES_NEXT_PAGE_DELAY_MS = 1500;
export const PLACES_MAX_RETRY_COUNT = 3;

// ---------------------------------------------------------------------------
// Target quality filters
// ---------------------------------------------------------------------------

export const MIN_RATING = 4.5;
export const MIN_USER_RATING_COUNT = 35;

export const EXCLUDED_DOMAINS: readonly string[] = [
  'facebook.com',
  'instagram.com',
  'tiktok.com',
  'youtube.com',
  'easy.co.il',
  'midrag.co.il',
  'b144.co.il',
  'd.co.il',
  'zap.co.il',
  'waze.com',
  'wa.me',
  'linktr.ee',
  // additional non-independent hosts commonly returned by Places
  'google.com',
  'business.site',
  'goo.gl',
  'whatsapp.com',
  'linkedin.com',
  'twitter.com',
  'x.com',
  // e-commerce stores and lead-generation portals: not single local service businesses
  'pro.co.il',
  'mizugi.co.il',
  'getmoving.co.il',
  'tovtoda.co.il',
  'odemc.co.il',
  'sdcosmeticsonline.com',
  'lublinerltd.co.il',
  'etzd.co.il',
  'manicure-shop.co.il',
  'zurdiy.com',
  // importer / product catalog and a dead (expired) domain found while auditing the saved analyses
  'azgerbi.com',
  'keren-kor.com',
  // timed out twice (2 attempts in each of 2 runs): replaced by another business
  'nco.co.il',
  // blocks automated browsers (HTTP 403), so it cannot be analyzed
  'kolhovala.com',
];

/** Business-name fragments of stores and portals; matching places are skipped before they become targets. */
export const EXCLUDED_NAME_KEYWORDS: readonly string[] = [
  'מחסן עצים',
  'חנות',
  'בשמים',
  'פורטל',
  'השוואת מחירים',
  'ציוד ל',
  'ריהוט',
  'טמבוריה',
];

/** Hard timeout for every Places API request, so a stalled connection can never hang the collector. */
export const PLACES_REQUEST_TIMEOUT_MS = 10_000;
/** Places requests allowed per missing quota slot (a request is one results page of one text query). */
export const MAX_QUERIES_PER_SLOT = 2;
/** Upper bound for closing the shared browser at the end of a scrape run. */
export const BROWSER_CLOSE_TIMEOUT_MS = 5_000;

/** UI labels of accessibility-widget panels; never conversion CTAs. */
export const ACCESSIBILITY_PANEL_CTA_TERMS: readonly string[] = [
  'מסך מלא',
  'מקשי קיצור',
  'ניגודיות',
  'הגדלת גופן',
  'הקטנת גופן',
  'איפוס',
  'נגישות',
];

/** Shopping-cart wording: a site showing it is a store, not a local service business. */
export const CART_INDICATOR_TERMS: readonly string[] = ['עגלת קניות', 'הוסיפי לסל', 'הוסף לסל', 'סל מוצרים', 'לכל המוצרים'];
/** Distinct cart indicators (in CTAs, floating elements or navigation) that mark a site as a store. */
export const MIN_CART_INDICATOR_COUNT = 2;
/**
 * Service-intent wording in headings, CTAs, navigation or floating elements. A site showing it is a service
 * business (it merely sells a few products on the side) and is never excluded as a store.
 */
export const SERVICE_OVERRIDE_TERMS: readonly string[] = ['קביעת תור', 'הזמן תור', 'זימון תור', 'הצעת מחיר', 'מחירון טיפולים'];

// ---------------------------------------------------------------------------
// Categories & queries
// ---------------------------------------------------------------------------

export const TARGET_CITIES: readonly string[] = [
  'תל אביב',
  'ירושלים',
  'חיפה',
  'ראשון לציון',
  'באר שבע',
  'פתח תקווה',
  'נתניה',
];

export interface SubNicheDefinition {
  subNiche: SubNiche;
  /** Hebrew service term used as the Places text query prefix: "<searchTerm> ב<city>". */
  searchTerm: string;
  /** Balanced quota: how many unique domains the collector tops each sub-niche up to, and the report's per-sub-niche cap. */
  targetCount: number;
}

/**
 * Every category is split into sub-niches with equal quotas so that no single profession
 * (e.g. barbers inside "appointments") dominates the statistics.
 */
export const SUB_NICHE_DEFINITIONS: Record<VerticalCategory, readonly SubNicheDefinition[]> = {
  emergency: [
    { subNiche: 'plumbers', searchTerm: 'אינסטלטור', targetCount: 4 },
    { subNiche: 'locksmiths', searchTerm: 'מנעולן', targetCount: 4 },
    { subNiche: 'ac-technicians', searchTerm: 'טכנאי מזגנים', targetCount: 4 },
    { subNiche: 'electricians', searchTerm: 'חשמלאי', targetCount: 4 },
    { subNiche: 'pest-control', searchTerm: 'מדביר', targetCount: 4 },
  ],
  appointments: [
    { subNiche: 'barbers', searchTerm: 'מספרת גברים', targetCount: 5 },
    { subNiche: 'cosmeticians', searchTerm: 'קוסמטיקאית', targetCount: 5 },
    { subNiche: 'nail-technicians', searchTerm: 'בניית ציפורניים', targetCount: 5 },
    { subNiche: 'brow-artists', searchTerm: 'עיצוב גבות', targetCount: 5 },
  ],
  portfolio: [
    { subNiche: 'carpenters', searchTerm: 'נגר', targetCount: 5 },
    { subNiche: 'aluminum-pergolas', searchTerm: 'מתקין פרגולות אלומיניום', targetCount: 5 },
    { subNiche: 'cleaning-companies', searchTerm: 'חברת ניקיון', targetCount: 5 },
    { subNiche: 'moving-companies', searchTerm: 'חברת הובלות', targetCount: 5 },
  ],
};

export const VERTICAL_CATEGORIES = Object.keys(SUB_NICHE_DEFINITIONS) as VerticalCategory[];

/** Kept for readability/back-compat: the plain list of search terms per category. */
export const CATEGORY_SERVICE_TERMS: Record<VerticalCategory, readonly string[]> = {
  emergency: SUB_NICHE_DEFINITIONS.emergency.map((definition) => definition.searchTerm),
  appointments: SUB_NICHE_DEFINITIONS.appointments.map((definition) => definition.searchTerm),
  portfolio: SUB_NICHE_DEFINITIONS.portfolio.map((definition) => definition.searchTerm),
};

/** "<service> ב<city>" for every target city of one sub-niche. */
export function buildSubNicheSearchQueries(definition: SubNicheDefinition): string[] {
  return TARGET_CITIES.map((city) => `${definition.searchTerm} ב${city}`);
}

/** Builds the cartesian product "<service> ב<city>" per category. */
export function buildSearchQueries(category: VerticalCategory): string[] {
  return SUB_NICHE_DEFINITIONS[category].flatMap(buildSubNicheSearchQueries);
}

export function getCategoryTargetCount(category: VerticalCategory): number {
  return SUB_NICHE_DEFINITIONS[category].reduce((total, definition) => total + definition.targetCount, 0);
}

/** Derives the sub-niche of a target collected before quotas existed, from its "<term> ב<city>" search query. */
export function resolveSubNiche(category: VerticalCategory, searchQuery: string): SubNiche | null {
  const matchingDefinition = SUB_NICHE_DEFINITIONS[category].find((definition) =>
    searchQuery.startsWith(`${definition.searchTerm} ב`),
  );
  return matchingDefinition?.subNiche ?? null;
}

// ---------------------------------------------------------------------------
// Scraper
// ---------------------------------------------------------------------------

export const SCRAPE_CONCURRENCY = 3;
export const SCRAPE_TIMEOUT_MS = 25_000;
export const NAVIGATION_TIMEOUT_MS = 15_000;
export const NETWORK_IDLE_TIMEOUT_MS = 3_000;
/** Pages with chat/analytics beacons rarely reach network idle, so this wait is deliberately short. */
export const POST_SCROLL_NETWORK_IDLE_TIMEOUT_MS = 1_500;
/** Step stays below the 844px viewport height so no lazy-load trigger zone is skipped. */
export const SCROLL_STEP_PX = 800;
export const SCROLL_STEP_DELAY_MS = 100;
export const MAX_SCROLL_STEP_COUNT = 30;
export const POPUP_DISMISS_DELAY_MS = 400;
export const SITEMAP_FETCH_TIMEOUT_MS = 6_000;
export const MAX_SITEMAP_CHILD_COUNT = 5;
/** Extra attempts after a TIMEOUT_ERROR / NAVIGATION_ERROR (each attempt keeps the strict SCRAPE_TIMEOUT_MS budget). */
export const SCRAPE_MAX_RETRY_COUNT = 1;
/** Late-rendering SPAs: wait until the DOM stops mutating before measuring. */
export const DOM_SETTLE_QUIET_PERIOD_MS = 400;
export const DOM_SETTLE_MAX_WAIT_MS = 1_500;
/** Consent bars usually mount a moment after load. */
export const CONSENT_BANNER_APPEAR_DELAY_MS = 500;
/** A page taller than this many viewports that yields fewer sections than the minimum is re-extracted once. */
export const MIN_RELIABLE_SECTION_COUNT = 3;
export const SECTION_CHECK_MIN_PAGE_HEIGHT_VIEWPORTS = 3;

export const MOBILE_VIEWPORT = { widthPx: 390, heightPx: 844 } as const;
export const DESKTOP_VIEWPORT = { widthPx: 1440, heightPx: 900 } as const;

export const MOBILE_USER_AGENT =
  'Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1';
export const DESKTOP_USER_AGENT =
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36';

export const BROWSER_LOCALE = 'he-IL';
export const BROWSER_TIMEZONE_ID = 'Asia/Jerusalem';

// ---------------------------------------------------------------------------
// Consent banners, popups and chat widgets (cleared before screenshots)
// Order of preference: decline non-essential > close/dismiss > accept.
// ---------------------------------------------------------------------------

/** Exact (case-insensitive) button labels that decline non-essential cookies. */
export const CONSENT_REJECT_TEXTS: readonly string[] = [
  'דחה הכל',
  'דחה הכול',
  'דחיית הכל',
  'דחייה',
  'דחה',
  'לא מאשר',
  'לא מאשרת',
  'לא מאשר/ת',
  'לא מסכים',
  'רק הכרחיות',
  'רק עוגיות הכרחיות',
  'עוגיות הכרחיות בלבד',
  'הכרחיות בלבד',
  'Reject all',
  'Reject',
  'Decline',
  'Deny',
  'Necessary only',
  'Only necessary',
  'Essential only',
];

/** Exact labels that dismiss a popup without opting in to anything. */
export const POPUP_CLOSE_TEXTS: readonly string[] = [
  'סגור',
  'סגירה',
  'לא תודה',
  'לא עכשיו',
  'אולי אחר כך',
  'Close',
  'No thanks',
  'Not now',
  'Maybe later',
  '×',
  '✕',
  '✖',
];

/** Last resort: accept-style labels (only clicked inside an overlay that looks like a consent/notice bar). */
export const CONSENT_ACCEPT_TEXTS: readonly string[] = [
  'אישור הכל',
  'אישור הכול',
  'אשר הכל',
  'אשר הכול',
  'אני מאשר',
  'אני מאשרת',
  'מאשר/ת',
  'מאשר',
  'מאשרת',
  'אישור וסגירה',
  'אישור',
  'אני מסכים',
  'אני מסכימה',
  'מסכים/ה',
  'מסכים',
  'קיבלתי',
  'הבנתי',
  'אוקיי',
  'קבל הכל',
  'Accept all',
  'Accept',
  'I agree',
  'Agree',
  'Got it',
  'OK',
  'Allow all',
];

export const CONSENT_REJECT_SELECTORS: readonly string[] = [
  '#onetrust-reject-all-handler',
  '#CybotCookiebotDialogBodyButtonDecline',
  '#CybotCookiebotDialogBodyLevelButtonLevelOptinDeclineAll',
  '.cmplz-deny',
  '.cky-btn-reject',
  '#cookie_action_close_header_reject',
  '.cli_settings_button + .wt-cli-reject-btn',
  '[data-hook="consent-banner-decline-button"]',
];

export const CONSENT_ACCEPT_SELECTORS: readonly string[] = [
  '#onetrust-accept-btn-handler',
  '#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll',
  '#CybotCookiebotDialogBodyButtonAccept',
  '.cky-btn-accept',
  '.cmplz-accept',
  '#cn-accept-cookie',
  '#cookie_action_close_header',
  '[data-hook="consent-banner-apply-button"]',
];

export const POPUP_CLOSE_SELECTORS: readonly string[] = [
  '[aria-label="close" i]',
  '[aria-label="Close dialog" i]',
  '[aria-label="סגור"]',
  '[aria-label="סגירה"]',
  'button.close',
  '.modal [data-dismiss="modal"]',
  '.modal [data-bs-dismiss="modal"]',
  '.elementor-popup-modal .dialog-close-button',
  '.pum-close',
  '.popup-close',
  '.mfp-close',
  '.fancybox-close-small',
];

/** Class / id / aria / text fragments that identify a cookie-consent container (matched case-insensitively). */
export const CONSENT_CONTAINER_KEYWORDS: readonly string[] = [
  'cookie',
  'consent',
  'gdpr',
  'ccpa',
  'cmp-',
  'cookiebot',
  'onetrust',
  'cky-',
  'cmplz',
  'עוגיות',
  'קוקיז',
];

/** Class / id fragments that identify a modal/popup overlay container. */
export const POPUP_CONTAINER_KEYWORDS: readonly string[] = [
  'modal',
  'popup',
  'pop-up',
  'popin',
  'overlay',
  'lightbox',
  'dialog',
  'newsletter',
  'subscribe',
  'exit-intent',
  'pum-',
];

/**
 * Third-party chat/helpdesk launchers that cover the fold in screenshots. Hidden only while screenshots are
 * taken (never WhatsApp / click-to-call launchers: those are conversion elements the analysis measures).
 */
export const CHAT_WIDGET_SELECTORS: readonly string[] = [
  '#tidio-chat',
  'iframe[src*="tidio"]',
  '#intercom-container',
  '.intercom-lightweight-app',
  '#crisp-chatbox',
  '#tawkchat-container',
  'iframe[src*="tawk.to"]',
  '#hubspot-messages-iframe-container',
  'iframe#launcher',
  '#livechat-compact-container',
  '#drift-widget-container',
  '.drift-frame-controller',
  '.fb_dialog',
  '.fb-customerchat',
  '[id^="chat-widget"]',
  '[class*="livechat" i]',
];

// ---------------------------------------------------------------------------
// Navigation page categorization (Hebrew + English keyword heuristics)
// ---------------------------------------------------------------------------

export const NAVIGATION_PAGE_KEYWORDS: Record<string, readonly string[]> = {
  'אודות': ['אודות', 'עלינו', 'מי אנחנו', 'about'],
  'שירותים': ['שירותים', 'השירותים', 'services', 'service'],
  'גלריה': ['גלריה', 'גלרייה', 'תיק עבודות', 'פרויקטים', 'עבודות', 'gallery', 'portfolio', 'projects'],
  'מחירון': ['מחירון', 'מחירים', 'מחיר', 'pricing', 'prices', 'price'],
  'אזורי שירות': ['אזורי שירות', 'אזורי פעילות', 'אזורים', 'areas', 'service-area'],
  'המלצות': ['המלצות', 'ביקורות', 'לקוחות ממליצים', 'testimonials', 'reviews'],
  'צור קשר': ['צור קשר', 'צרו קשר', 'יצירת קשר', 'contact'],
  'שאלות נפוצות': ['שאלות נפוצות', 'שאלות ותשובות', 'faq'],
  'בלוג': ['בלוג', 'מאמרים', 'כתבות', 'blog', 'articles'],
  'קביעת תור': ['קביעת תור', 'זימון תור', 'הזמנת תור', 'תורים', 'booking', 'book'],
  'נגישות': ['הצהרת נגישות', 'נגישות', 'accessibility'],
};

// ---------------------------------------------------------------------------
// Section heuristics (keywords matched against section heading/id/class text)
// ---------------------------------------------------------------------------

/**
 * Insertion order is the match priority: more specific section types come first
 * (e.g. "אזורי שירות" must resolve to ServiceAreas before the generic "שירות" → ServicesPricing).
 */
export const SECTION_KEYWORDS: Record<string, readonly string[]> = {
  Faq: ['שאלות נפוצות', 'שאלות ותשובות', 'faq'],
  Reviews: ['המלצות', 'ביקורות', 'ממליצים', 'מה אומרים', 'testimonial', 'review'],
  // "שרות" (without yod) is a very common spelling on Israeli sites — keep both variants
  ServiceAreas: ['אזורי שירות', 'אזורי שרות', 'אזורי פעילות', 'אזורי', 'אזורים', 'ערים', 'service-area', 'areas'],
  Gallery: ['גלריה', 'גלרייה', 'תיק עבודות', 'עבודות', 'פרויקטים', 'gallery', 'portfolio', 'project'],
  // About precedes ServicesPricing: "אודות שרות הוגן" is an About heading that merely contains "שרות"
  About: ['אודות', 'עלינו', 'מי אנחנו', 'about', 'שנות ניסיון'],
  ServicesPricing: ['מחירון', 'מחירים', 'חבילות', 'טיפולים', 'שירותים', 'השירותים', 'שירות', 'שרותים', 'שרות', 'service', 'pricing', 'price'],
  ContactMap: ['צור קשר', 'צרו קשר', 'השאירו פרטים', 'דברו איתנו', 'contact', 'מפה', 'הגעה', 'כתובת', 'map'],
};

/** A heading containing one of these promises prices on the page (shipping banners with "299 ש"ח" must not count). */
export const PRICE_HEADING_KEYWORDS: readonly string[] = ['מחירון', 'מחירים', 'כמה עולה', 'עלות', 'תעריפים'];

/** Minimum distinct ₪ amounts in page content (outside header/footer/fixed bars) to call pricing "visible". */
export const MIN_DISTINCT_PRICE_COUNT = 2;

/** Israeli cities whose repeated mention marks a "service areas" block. */
export const ISRAELI_CITY_NAMES: readonly string[] = [
  'תל אביב', 'ירושלים', 'חיפה', 'ראשון לציון', 'באר שבע', 'פתח תקווה', 'נתניה', 'אשדוד', 'אשקלון', 'רחובות',
  'בני ברק', 'בת ים', 'חולון', 'רמת גן', 'גבעתיים', 'הרצליה', 'רעננה', 'כפר סבא', 'הוד השרון', 'רמת השרון',
  'מודיעין', 'לוד', 'רמלה', 'נס ציונה', 'יבנה', 'קריית גת', 'קריית אתא', 'קריית ביאליק', 'קריית מוצקין',
  'קריית ים', 'נהריה', 'עכו', 'חדרה', 'אור יהודה', 'יהוד', 'גבעת שמואל', 'קריית אונו', 'אילת', 'טבריה',
  'עפולה', 'כרמיאל', 'נתיבות', 'שדרות', 'אופקים', 'דימונה', 'ערד', 'בית שמש', 'מעלה אדומים', 'שוהם',
  'גוש דן', 'השרון', 'השפלה', 'המרכז', 'הצפון', 'הדרום', 'שרון',
];

/** Minimum distinct city mentions in one block for the ServiceAreas structural signal. */
export const MIN_CITY_MENTION_COUNT = 5;

// ---------------------------------------------------------------------------
// CTA classification & noise filtering
// ---------------------------------------------------------------------------

/** Exact labels of generic form-submit buttons (dropped when inside a form already counted under forms). */
export const FORM_SUBMIT_TEXTS: readonly string[] = [
  'שלח', 'שליחה', 'שלחו', 'שלח הודעה', 'שליחת הודעה', 'שלח פנייה', 'שלחו פנייה', 'שלח טופס', 'שלחו הודעה', 'Submit', 'Send',
];

/** Accessibility-widget triggers, skip links, menu toggles, search, cart/login, language & carousel controls. */
export const NON_CONVERSION_CTA_TERMS: readonly string[] = [
  'נגישות', 'נגיש', 'accessibility', 'a11y', 'כלי נגישות', 'סרגל נגישות',
  'דלג לתוכן', 'דילוג לתוכן', 'skip to content', 'skip to main',
  'תפריט', 'פתיחת תפריט', 'פתח תפריט', 'תפריט ניווט', 'סגירת תפריט', 'menu', 'toggle navigation',
  'חיפוש', 'חפש', 'search',
  'העגלה שלי', 'סל קניות', 'עגלת קניות', 'my cart', 'shopping cart', 'הוספה לסל', 'הוסף לסל', 'add to cart',
  'התחברות', 'הרשמה', 'login', 'sign in', 'אזור אישי',
  'english', 'עברית', 'العربية', 'русский', 'language', 'שפה',
  'בחירת קבצים', 'choose file',
  'go to slide', 'previous slide', 'next slide', 'הקודם', 'הבא', 'previous', 'next',
  'נפתח בחלון חדש', 'opens in a new window',
];

/** Social-network hosts: profile links are not conversion CTAs. */
export const SOCIAL_HOST_FRAGMENTS: readonly string[] = [
  'facebook.com', 'instagram.com', 'youtube.com', 'youtu.be', 'tiktok.com', 'linkedin.com', 'twitter.com',
  'x.com/', 'pinterest.', 't.me/', 'telegram.me',
];

export const CTA_BOOKING_TERMS: readonly string[] = [
  'קביעת תור', 'קבע תור', 'לקבוע תור', 'הזמן תור', 'הזמנת תור', 'להזמנת תור', 'זימון תור', 'book now', 'book', 'appointment',
];

export const CTA_QUOTE_TERMS: readonly string[] = [
  'הצעת מחיר', 'קבלו הצעה', 'קבל הצעה', 'לקבלת הצעה', 'קבלת הצעת', 'ייעוץ חינם', 'ייעוץ', 'quote',
];

/** Accessibility-trigger vocabulary for the generic floating-trigger detector. */
export const ACCESSIBILITY_TRIGGER_TERMS: readonly string[] = [
  'נגישות', 'נגיש', 'accessibility', 'a11y', 'accessible',
];

// ---------------------------------------------------------------------------
// Tech detection signatures
// ---------------------------------------------------------------------------

export const BOOKING_SIGNATURES: Record<string, readonly string[]> = {
  Cal: ['cal.com'],
  Calendly: ['calendly.com'],
  WixBookings: ['wix-bookings', 'bookings-widget', '/book-online'],
  Booksy: ['booksy.com'],
  SimplyBook: ['simplybook'],
  Plik: ['plik.co.il'],
  Tor4You: ['tor4you'],
};

/** Lower-cased substrings searched in the page HTML (scripts, iframes, ids, classes). */
export const ACCESSIBILITY_WIDGET_SIGNATURES: Record<string, readonly string[]> = {
  Enable: ['enable.co.il', 'enable-accessibility', 'enable-toast', 'indmenu', 'ind-menu'],
  UserWay: ['userway', 'uw-widget', 'uwaw'],
  EqualWeb: ['equalweb', 'nagich.co.il', 'interactiveaccessibility'],
  NagishLi: ['nagishli', 'nagish.li', 'nl_link'],
  Sitelinx: ['sitelinx'],
  Ally: ['ea11y', 'ally-widget', 'elementor-one-accessibility'],
  AccessiBe: ['acsbapp', 'acsb.js', 'accessibe', 'acsb-trigger', 'acsb-widget'],
  WpAccessibility: ['wp-accessibility', 'wpa-toolbar', 'wpa-skiplink'],
  OneClickAccessibility: ['pojo-a11y', 'pojo-accessibility', 'one-click-accessibility'],
  Sogo: ['sogo-accessibility', 'sogoaccessibility', 'sogo.co.il'],
  OneTap: ['onetap'],
};

/** Reported when no vendor signature matches but a floating/small control is labelled "נגישות" / "accessibility". */
export const GENERIC_ACCESSIBILITY_TRIGGER_NAME = 'GenericAccessibilityTrigger';

// ---------------------------------------------------------------------------
// Report
// ---------------------------------------------------------------------------

/** Platform fallback stacks, not design choices: excluded from the "top fonts" statistics. */
export const SYSTEM_FONT_FAMILIES: readonly string[] = [
  '-apple-system',
  'blinkmacsystemfont',
  'system-ui',
  'ui-sans-serif',
  'ui-serif',
  'ui-monospace',
  'sans-serif',
  'serif',
  'monospace',
  'segoe ui',
  'helvetica neue',
];

/** Two palette colors closer than this (Euclidean RGB distance, 0–441) are reported as one color. */
export const COLOR_GROUPING_MAX_DISTANCE = 48;

export const TOP_SECTION_SEQUENCE_COUNT = 3;
export const TOP_CTA_TEXT_COUNT = 10;
export const TOP_NAVIGATION_PAGE_COUNT = 8;
export const TOP_COLOR_COUNT = 6;
export const TOP_FONT_COUNT = 5;

export function getGooglePlacesApiKey(): string {
  const apiKey = process.env.GOOGLE_PLACES_API_KEY;
  if (!apiKey) {
    throw new Error('CONFIGURATION_ERROR: GOOGLE_PLACES_API_KEY is missing. Copy .env.example to .env and set it.');
  }
  return apiKey;
}

export function toIsoDate(date: Date = new Date()): string {
  return date.toISOString().slice(0, 10);
}

/** True when the given module (import.meta.url) is the process entry point, e.g. `tsx src/collector.ts`. */
export function isEntryModule(moduleUrl: string): boolean {
  const entryScriptPath = process.argv[1];
  if (!entryScriptPath) return false;
  const normalizePath = (filePath: string): string =>
    path.resolve(filePath).replace(/\.(ts|js)$/, '').toLowerCase();
  return normalizePath(fileURLToPath(moduleUrl)) === normalizePath(entryScriptPath);
}

export function delay(durationMs: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, durationMs));
}

/** Logs with an ISO-8601 timestamp prefix. */
export function logInfo(message: string): void {
  console.log(`[${new Date().toISOString()}] ${message}`);
}

export function logError(message: string): void {
  console.error(`[${new Date().toISOString()}] ${message}`);
}
