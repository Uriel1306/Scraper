import { z } from 'zod';

// ---------------------------------------------------------------------------
// Enums
// ---------------------------------------------------------------------------

export const VerticalCategory = z.enum(['emergency', 'appointments', 'portfolio']);
export type VerticalCategory = z.infer<typeof VerticalCategory>;

export const ScrapeStatus = z.enum(['Pending', 'Processing', 'Completed', 'Failed']);
export type ScrapeStatus = z.infer<typeof ScrapeStatus>;

export const ScrapeErrorCode = z.enum([
  'TIMEOUT_ERROR',
  'BLOCKED_ACCESS',
  'NAVIGATION_ERROR',
  'VALIDATION_ERROR',
  'UNKNOWN_ERROR',
]);
export type ScrapeErrorCode = z.infer<typeof ScrapeErrorCode>;

export const SectionType = z.enum([
  'Hero',
  'ServicesPricing',
  'Gallery',
  'Reviews',
  'About',
  'Faq',
  'ServiceAreas',
  'ContactMap',
  'Footer',
  'Unknown',
]);
export type SectionType = z.infer<typeof SectionType>;

export const CmsPlatform = z.enum(['Wix', 'ElementorWordPress', 'WordPress', 'Webflow', 'Shopify', 'Custom']);
export type CmsPlatform = z.infer<typeof CmsPlatform>;

// ---------------------------------------------------------------------------
// Step 1 — Google Places DTOs & BusinessTarget
// ---------------------------------------------------------------------------

export interface PlacesSearchRequestPayload {
  textQuery: string;
  languageCode: string;
  regionCode: string;
  pageSize: number;
  pageToken?: string;
}

export const PlaceResult = z.object({
  id: z.string(),
  displayName: z.object({ text: z.string(), languageCode: z.string().optional() }).optional(),
  websiteUri: z.string().optional(),
  rating: z.number().optional(),
  userRatingCount: z.number().optional(),
  formattedAddress: z.string().optional(),
});
export type PlaceResult = z.infer<typeof PlaceResult>;

export const PlacesSearchResponse = z.object({
  places: z.array(PlaceResult).optional(),
  nextPageToken: z.string().optional(),
});
export type PlacesSearchResponse = z.infer<typeof PlacesSearchResponse>;

/** Narrow service niche inside a VerticalCategory, e.g. "barbers", "nails", "pergolas". Defined in config.ts. */
export const SubNiche = z.string().min(1);
export type SubNiche = z.infer<typeof SubNiche>;

export const BusinessTarget = z.object({
  placeId: z.string(),
  businessName: z.string(),
  category: VerticalCategory,
  /** Optional for backwards compatibility: targets collected before sub-niche quotas lack it (derived from searchQuery). */
  subNiche: SubNiche.optional(),
  searchQuery: z.string(),
  websiteUri: z.string().url(),
  normalizedDomain: z.string(),
  rating: z.number().min(0).max(5),
  userRatingCount: z.number().int().nonnegative(),
  formattedAddress: z.string().nullable(),
  collectedAt: z.string(),
});
export type BusinessTarget = z.infer<typeof BusinessTarget>;

export const TargetsFile = z.object({
  generatedAt: z.string(),
  targetCount: z.number().int(),
  targets: z.array(BusinessTarget),
});
export type TargetsFile = z.infer<typeof TargetsFile>;

// ---------------------------------------------------------------------------
// Step 2 — SiteAnalysis
// ---------------------------------------------------------------------------

export const HeadingInfo = z.object({
  text: z.string(),
  fontSizePx: z.number().nullable(),
});

export const SeoInfo = z.object({
  title: z.string().nullable(),
  metaDescription: z.string().nullable(),
  h1: HeadingInfo.nullable(),
  h1Count: z.number().int().nonnegative(),
  h2Texts: z.array(z.string()),
  h3Texts: z.array(z.string()),
  hasSchemaMarkup: z.boolean(),
  schemaTypes: z.array(z.string()),
  htmlLang: z.string().nullable(),
  htmlDir: z.string().nullable(),
});

export const AboveFoldInfo = z.object({
  viewportHeightPx: z.number(),
  hasH1AboveFold: z.boolean(),
  hasClickToCallAboveFold: z.boolean(),
  hasWhatsappAboveFold: z.boolean(),
  hasLeadFormAboveFold: z.boolean(),
  hasHeroMediaAboveFold: z.boolean(),
});

export const DetectedSection = z.object({
  sectionType: SectionType,
  headingText: z.string().nullable(),
  topOffsetPx: z.number(),
  heightPx: z.number(),
});

export const CtaKind = z.enum(['ClickToCall', 'Whatsapp', 'Email', 'Navigation', 'Booking', 'Quote', 'Generic']);
export type CtaKind = z.infer<typeof CtaKind>;

export const CallToAction = z.object({
  text: z.string(),
  href: z.string().nullable(),
  backgroundColor: z.string().nullable(),
  textColor: z.string().nullable(),
  isAboveTheFold: z.boolean(),
  /** Conversion intent of the CTA. Defaults to Generic so analysis.json files written before this field still validate. */
  ctaKind: CtaKind.default('Generic'),
});
export type CallToAction = z.infer<typeof CallToAction>;

export const FloatingElement = z.object({
  description: z.string(),
  position: z.enum(['fixed', 'sticky']),
  pinnedEdge: z.enum(['bottom', 'top', 'left', 'right', 'unknown']),
  href: z.string().nullable(),
  isWhatsapp: z.boolean(),
  isClickToCall: z.boolean(),
});

export const ContactInfo = z.object({
  phoneNumbers: z.array(z.string()),
  whatsappLinks: z.array(z.string()),
  emailLinks: z.array(z.string()),
  navigationLinks: z.array(z.string()),
});

export const FormInfo = z.object({
  fieldCount: z.number().int().nonnegative(),
  fieldTypes: z.array(z.string()),
  placeholders: z.array(z.string()),
  isLeadForm: z.boolean(),
  isAboveTheFold: z.boolean(),
});

export const FeatureInfo = z.object({
  cmsPlatform: CmsPlatform,
  bookingSystems: z.array(z.string()),
  thirdPartyIframeHosts: z.array(z.string()),
  accessibilityWidgets: z.array(z.string()),
  galleryImageCount: z.number().int().nonnegative(),
  totalImageCount: z.number().int().nonnegative(),
  formCount: z.number().int().nonnegative(),
  forms: z.array(FormInfo),
  hasVisiblePricing: z.boolean(),
  hasMapEmbed: z.boolean(),
  hasFaq: z.boolean(),
});

export const DesignTokens = z.object({
  bodyBackgroundColor: z.string().nullable(),
  cardSurfaceColor: z.string().nullable(),
  primaryTextColor: z.string().nullable(),
  primaryCtaBackgroundColor: z.string().nullable(),
  headingFontFamilies: z.array(z.string()),
  bodyFontFamilies: z.array(z.string()),
  fontFamilies: z.array(z.string()),
});
export type DesignTokens = z.infer<typeof DesignTokens>;

export const NavigationLink = z.object({
  text: z.string(),
  href: z.string(),
  pageCategory: z.string().nullable(),
});

export const NavigationInfo = z.object({
  internalLinks: z.array(NavigationLink),
  pageCategories: z.array(z.string()),
});

export const SitemapInfo = z.object({
  isAvailable: z.boolean(),
  pageCount: z.number().int().nonnegative(),
  slugs: z.array(z.string()),
});

export const ScreenshotPaths = z.object({
  mobileFold: z.string().nullable(),
  mobileFull: z.string().nullable(),
  desktopFold: z.string().nullable(),
});

export const SiteAnalysis = z.object({
  target: BusinessTarget,
  finalUrl: z.string(),
  scrapedAt: z.string(),
  scrapeDurationMs: z.number(),
  seo: SeoInfo,
  aboveFold: AboveFoldInfo,
  sections: z.array(DetectedSection),
  callsToAction: z.array(CallToAction),
  floatingElements: z.array(FloatingElement),
  contacts: ContactInfo,
  features: FeatureInfo,
  designTokens: DesignTokens,
  navigation: NavigationInfo,
  sitemap: SitemapInfo,
  screenshots: ScreenshotPaths,
  /** Rendered document height at extraction time; null for analysis.json files written before this field existed. */
  pageHeightPx: z.number().nullable().default(null),
});
export type SiteAnalysis = z.infer<typeof SiteAnalysis>;

/** Raw shape returned by the in-page DOM extractor (before merging with target/sitemap/screenshots). */
export const DomExtraction = SiteAnalysis.pick({
  seo: true,
  aboveFold: true,
  sections: true,
  callsToAction: true,
  floatingElements: true,
  contacts: true,
  features: true,
  designTokens: true,
  pageHeightPx: true,
}).extend({
  navigationAnchors: z.array(z.object({ text: z.string(), href: z.string() })),
});
export type DomExtraction = z.infer<typeof DomExtraction>;

export const ScrapeLogEntry = z.object({
  normalizedDomain: z.string(),
  category: VerticalCategory,
  status: ScrapeStatus,
  errorCode: ScrapeErrorCode.optional(),
  errorMessage: z.string().optional(),
  durationMs: z.number().optional(),
  attemptCount: z.number().int().positive().optional(),
  loggedAt: z.string(),
});
export type ScrapeLogEntry = z.infer<typeof ScrapeLogEntry>;
