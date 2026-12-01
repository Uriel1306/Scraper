import { copyFile, mkdir, readFile, writeFile } from 'node:fs/promises';

import {
  EXCLUDED_DOMAINS,
  EXCLUDED_NAME_KEYWORDS,
  MAX_QUERIES_PER_SLOT,
  MIN_RATING,
  MIN_USER_RATING_COUNT,
  OUTPUT_DIR,
  PLACES_FIELD_MASK,
  PLACES_LANGUAGE_CODE,
  PLACES_MAX_PAGES_PER_QUERY,
  PLACES_MAX_RETRY_COUNT,
  PLACES_NEXT_PAGE_DELAY_MS,
  PLACES_PAGE_SIZE,
  PLACES_REGION_CODE,
  PLACES_REQUEST_DELAY_MS,
  PLACES_REQUEST_TIMEOUT_MS,
  PLACES_TEXT_SEARCH_ENDPOINT,
  SUB_NICHE_DEFINITIONS,
  TARGETS_FILE_PATH,
  VERTICAL_CATEGORIES,
  buildSubNicheSearchQueries,
  delay,
  getGooglePlacesApiKey,
  isEntryModule,
  logError,
  logInfo,
  resolveSubNiche,
  type SubNicheDefinition,
} from './config.js';
import {
  BusinessTarget,
  PlacesSearchResponse,
  TargetsFile,
  type PlaceResult,
  type PlacesSearchRequestPayload,
  type SubNiche,
  type VerticalCategory,
} from './schema.js';

const TARGETS_BACKUP_FILE_PATH = TARGETS_FILE_PATH.replace(/\.json$/, '.backup.json');

// ---------------------------------------------------------------------------
// Domain helpers
// ---------------------------------------------------------------------------

/** Strips protocol, `www.`, port and path: "https://www.Example.co.il/a?b" -> "example.co.il". */
export function normalizeDomain(websiteUri: string): string | null {
  try {
    const parsedUrl = new URL(websiteUri.trim());
    if (parsedUrl.protocol !== 'http:' && parsedUrl.protocol !== 'https:') return null;
    return parsedUrl.hostname.toLowerCase().replace(/^www\./, '');
  } catch {
    return null;
  }
}

export function isExcludedDomain(normalizedDomain: string): boolean {
  return EXCLUDED_DOMAINS.some(
    (excludedDomain) => normalizedDomain === excludedDomain || normalizedDomain.endsWith(`.${excludedDomain}`),
  );
}

/** Stores and portals by business name ("מחסן עצים …", "פורטל …", "השוואת מחירים …"). */
export function isNonServiceBusiness(businessName: string): boolean {
  return EXCLUDED_NAME_KEYWORDS.some((excludedKeyword) => businessName.includes(excludedKeyword));
}

function hasQualifyingReputation(place: PlaceResult): boolean {
  return (place.rating ?? 0) >= MIN_RATING && (place.userRatingCount ?? 0) >= MIN_USER_RATING_COUNT;
}

/** Favors high ratings backed by many reviews. */
export function computeQualityScore(target: BusinessTarget): number {
  return target.rating * Math.log10(target.userRatingCount + 1);
}

// ---------------------------------------------------------------------------
// Google Places API (New) — Text Search
// ---------------------------------------------------------------------------

async function searchPlacesPage(
  apiKey: string,
  requestPayload: PlacesSearchRequestPayload,
): Promise<PlacesSearchResponse> {
  for (let attemptNumber = 1; attemptNumber <= PLACES_MAX_RETRY_COUNT; attemptNumber++) {
    const response = await fetch(PLACES_TEXT_SEARCH_ENDPOINT, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Goog-Api-Key': apiKey,
        'X-Goog-FieldMask': PLACES_FIELD_MASK,
      },
      body: JSON.stringify(requestPayload),
      signal: AbortSignal.timeout(PLACES_REQUEST_TIMEOUT_MS),
    });

    if (response.ok) {
      const parseResult = PlacesSearchResponse.safeParse(await response.json());
      if (!parseResult.success) {
        throw new Error(`VALIDATION_ERROR: unexpected Places response shape — ${parseResult.error.message}`);
      }
      return parseResult.data;
    }

    const isRetryable = response.status === 429 || response.status >= 500;
    const responseBody = await response.text();
    if (!isRetryable || attemptNumber === PLACES_MAX_RETRY_COUNT) {
      const errorCode = response.status === 403 || response.status === 401 ? 'BLOCKED_ACCESS' : 'API_ERROR';
      throw new Error(`${errorCode}: Places API HTTP ${response.status} — ${responseBody.slice(0, 300)}`);
    }
    const backoffDelayMs = 1000 * 2 ** attemptNumber;
    logError(`Places API HTTP ${response.status}, retrying in ${backoffDelayMs}ms (attempt ${attemptNumber})`);
    await delay(backoffDelayMs);
  }
  throw new Error('API_ERROR: retry loop exhausted');
}

interface PlacesSearchResult {
  places: PlaceResult[];
  /** Places API requests spent on this query (one per results page). */
  requestCount: number;
}

async function searchPlaces(apiKey: string, textQuery: string, maxRequestCount: number): Promise<PlacesSearchResult> {
  const collectedPlaces: PlaceResult[] = [];
  let pageToken: string | undefined;
  let requestCount = 0;

  for (let pageIndex = 0; pageIndex < Math.min(PLACES_MAX_PAGES_PER_QUERY, maxRequestCount); pageIndex++) {
    const requestPayload: PlacesSearchRequestPayload = {
      textQuery,
      languageCode: PLACES_LANGUAGE_CODE,
      regionCode: PLACES_REGION_CODE,
      pageSize: PLACES_PAGE_SIZE,
      ...(pageToken ? { pageToken } : {}),
    };
    requestCount++;
    const searchResponse = await searchPlacesPage(apiKey, requestPayload);
    collectedPlaces.push(...(searchResponse.places ?? []));

    pageToken = searchResponse.nextPageToken;
    if (!pageToken) break;
    await delay(PLACES_NEXT_PAGE_DELAY_MS);
  }
  return { places: collectedPlaces, requestCount };
}

// ---------------------------------------------------------------------------
// Existing targets & quota planning (pure, unit-testable)
// ---------------------------------------------------------------------------

export interface SubNicheTopUpPlan {
  category: VerticalCategory;
  definition: SubNicheDefinition;
  existingCount: number;
  missingCount: number;
}

/** Fills in `subNiche` for targets collected before quotas existed. Targets that cannot be resolved are kept as-is. */
export function backfillSubNiches(targets: BusinessTarget[]): BusinessTarget[] {
  return targets.map((target) => {
    if (target.subNiche) return target;
    const resolvedSubNiche = resolveSubNiche(target.category, target.searchQuery);
    return resolvedSubNiche ? { ...target, subNiche: resolvedSubNiche } : target;
  });
}

/** For every sub-niche: how many valid targets exist and how many are missing to reach its quota (never negative). */
export function planSubNicheTopUp(existingTargets: BusinessTarget[]): SubNicheTopUpPlan[] {
  return VERTICAL_CATEGORIES.flatMap((category) =>
    SUB_NICHE_DEFINITIONS[category].map((definition) => {
      const existingCount = existingTargets.filter(
        (target) => target.category === category && target.subNiche === definition.subNiche,
      ).length;
      return { category, definition, existingCount, missingCount: Math.max(0, definition.targetCount - existingCount) };
    }),
  );
}

/** Highest-quality unclaimed candidates, one per domain, up to `missingCount`. */
export function selectTopUpTargets(
  candidates: BusinessTarget[],
  missingCount: number,
  claimedDomains: ReadonlySet<string>,
): BusinessTarget[] {
  const bestCandidateByDomain = new Map<string, BusinessTarget>();
  for (const candidate of candidates) {
    if (claimedDomains.has(candidate.normalizedDomain)) continue;
    const knownCandidate = bestCandidateByDomain.get(candidate.normalizedDomain);
    if (!knownCandidate || computeQualityScore(candidate) > computeQualityScore(knownCandidate)) {
      bestCandidateByDomain.set(candidate.normalizedDomain, candidate);
    }
  }
  return [...bestCandidateByDomain.values()]
    .sort((first, second) => computeQualityScore(second) - computeQualityScore(first))
    .slice(0, missingCount);
}

async function readExistingTargets(): Promise<BusinessTarget[]> {
  let rawTargetsFile: string;
  try {
    rawTargetsFile = await readFile(TARGETS_FILE_PATH, 'utf8');
  } catch {
    return [];
  }
  const parseResult = TargetsFile.safeParse(JSON.parse(rawTargetsFile));
  if (!parseResult.success) {
    throw new Error(
      `VALIDATION_ERROR: ${TARGETS_FILE_PATH} does not match the BusinessTarget schema — refusing to overwrite it. ${parseResult.error.message.slice(0, 300)}`,
    );
  }
  return backfillSubNiches(parseResult.data.targets);
}

// ---------------------------------------------------------------------------
// Candidate collection
// ---------------------------------------------------------------------------

function toBusinessTarget(
  place: PlaceResult,
  category: VerticalCategory,
  subNiche: SubNiche,
  searchQuery: string,
  collectedAt: string,
): BusinessTarget | null {
  if (!place.websiteUri || !hasQualifyingReputation(place)) return null;
  if (isNonServiceBusiness(place.displayName?.text ?? '')) return null;
  const normalizedDomain = normalizeDomain(place.websiteUri);
  if (!normalizedDomain || isExcludedDomain(normalizedDomain)) return null;

  const parseResult = BusinessTarget.safeParse({
    placeId: place.id,
    businessName: place.displayName?.text ?? normalizedDomain,
    category,
    subNiche,
    searchQuery,
    websiteUri: place.websiteUri,
    normalizedDomain,
    rating: place.rating,
    userRatingCount: place.userRatingCount,
    formattedAddress: place.formattedAddress ?? null,
    collectedAt,
  });
  return parseResult.success ? parseResult.data : null;
}

async function collectSubNicheCandidates(
  apiKey: string,
  plan: SubNicheTopUpPlan,
  claimedDomains: ReadonlySet<string>,
  collectedAt: string,
): Promise<BusinessTarget[]> {
  const { category, definition, missingCount } = plan;
  const candidatesByDomain = new Map<string, BusinessTarget>();

  // API quota guard: at most MAX_QUERIES_PER_SLOT requests per missing slot, never more.
  let remainingRequestCount = missingCount * MAX_QUERIES_PER_SLOT;

  for (const searchQuery of buildSubNicheSearchQueries(definition)) {
    if (remainingRequestCount <= 0) break;
    try {
      const { places, requestCount } = await searchPlaces(apiKey, searchQuery, remainingRequestCount);
      remainingRequestCount -= requestCount;
      for (const place of places) {
        const candidate = toBusinessTarget(place, category, definition.subNiche, searchQuery, collectedAt);
        if (!candidate || claimedDomains.has(candidate.normalizedDomain)) continue;
        const knownCandidate = candidatesByDomain.get(candidate.normalizedDomain);
        if (!knownCandidate || computeQualityScore(candidate) > computeQualityScore(knownCandidate)) {
          candidatesByDomain.set(candidate.normalizedDomain, candidate);
        }
      }
      logInfo(`[${category}/${definition.subNiche}] "${searchQuery}" → ${places.length} places, pool ${candidatesByDomain.size}/${missingCount}, ${remainingRequestCount} request(s) left`);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      if (message.startsWith('BLOCKED_ACCESS')) throw error; // bad key — abort everything
      remainingRequestCount -= 1; // a failed attempt still counts against the budget, so it can never loop endlessly
      logError(`[${category}/${definition.subNiche}] "${searchQuery}" failed: ${message}`);
    }
    if (candidatesByDomain.size >= missingCount) break; // quota can be filled — stop querying immediately
    await delay(PLACES_REQUEST_DELAY_MS);
  }
  return [...candidatesByDomain.values()];
}

// ---------------------------------------------------------------------------
// Pipeline
// ---------------------------------------------------------------------------

export interface CollectorOptions {
  /** Print the quota plan and exit without calling the Places API or touching targets.json. */
  isPlanOnly: boolean;
  /** Ignore previously collected targets and search for every sub-niche again (the old file is kept as targets.backup.json). */
  isFreshRun: boolean;
}

function parseCollectorOptions(cliArguments: string[]): CollectorOptions {
  return { isPlanOnly: cliArguments.includes('--plan-only'), isFreshRun: cliArguments.includes('--fresh') };
}

function logTopUpPlan(topUpPlans: SubNicheTopUpPlan[]): void {
  for (const plan of topUpPlans) {
    logInfo(
      `[${plan.category}/${plan.definition.subNiche}] have ${plan.existingCount}/${plan.definition.targetCount}` +
        (plan.missingCount > 0 ? ` → top-up ${plan.missingCount}` : ' ✓'),
    );
  }
}

/**
 * Incremental collector: reads output/targets.json, queries Places ONLY for sub-niches below their quota,
 * and appends the new unique domains. Existing targets are never removed or reordered.
 */
export async function collectTargets(
  options: CollectorOptions = parseCollectorOptions(process.argv.slice(2)),
): Promise<BusinessTarget[]> {
  const existingTargets = options.isFreshRun ? [] : await readExistingTargets();
  if (options.isFreshRun && !options.isPlanOnly) {
    await mkdir(OUTPUT_DIR, { recursive: true });
    await copyFile(TARGETS_FILE_PATH, TARGETS_BACKUP_FILE_PATH).catch(() => undefined); // no previous file is fine
    logInfo('Fresh run: previous targets are ignored (a copy stays in targets.backup.json).');
  }
  const topUpPlans = planSubNicheTopUp(existingTargets);
  logInfo(`Using ${existingTargets.length} existing targets from ${TARGETS_FILE_PATH}${options.isFreshRun ? ' (fresh run → none)' : ''}`);
  logTopUpPlan(topUpPlans);
  if (options.isPlanOnly) return existingTargets;

  const plansNeedingTopUp = topUpPlans.filter((plan) => plan.missingCount > 0);
  if (plansNeedingTopUp.length === 0) {
    logInfo('All sub-niche quotas are met — nothing to collect.');
    return existingTargets;
  }

  const apiKey = getGooglePlacesApiKey();
  const collectedAt = new Date().toISOString();
  const claimedDomains = new Set(existingTargets.map((target) => target.normalizedDomain));
  const newTargets: BusinessTarget[] = [];

  // Saved after every sub-niche: an interrupted run (Ctrl+C, network drop, deleted folder) resumes where it stopped
  // instead of losing everything, because the next run only tops up the sub-niches that are still below quota.
  const saveTargets = async (): Promise<BusinessTarget[]> => {
    const mergedTargets = [...existingTargets, ...newTargets];
    const targetsFile: TargetsFile = { generatedAt: collectedAt, targetCount: mergedTargets.length, targets: mergedTargets };
    await mkdir(OUTPUT_DIR, { recursive: true });
    await writeFile(TARGETS_FILE_PATH, JSON.stringify(targetsFile, null, 2), 'utf8');
    return mergedTargets;
  };
  await mkdir(OUTPUT_DIR, { recursive: true });
  if (existingTargets.length > 0) await copyFile(TARGETS_FILE_PATH, TARGETS_BACKUP_FILE_PATH);

  for (const plan of plansNeedingTopUp) {
    const candidates = await collectSubNicheCandidates(apiKey, plan, claimedDomains, collectedAt);
    const selectedTargets = selectTopUpTargets(candidates, plan.missingCount, claimedDomains);
    selectedTargets.forEach((target) => claimedDomains.add(target.normalizedDomain));
    newTargets.push(...selectedTargets);
    await saveTargets();

    const shortfallNote = selectedTargets.length < plan.missingCount ? ` (short by ${plan.missingCount - selectedTargets.length})` : '';
    logInfo(`[${plan.category}/${plan.definition.subNiche}] added ${selectedTargets.length}/${plan.missingCount}${shortfallNote}`);
  }

  const mergedTargets = await saveTargets();
  logInfo(`Saved ${mergedTargets.length} targets (${newTargets.length} new) to ${TARGETS_FILE_PATH}`);
  return mergedTargets;
}

if (isEntryModule(import.meta.url)) {
  // Explicit exit: no keep-alive socket or timer may keep the process hanging after the work is done.
  collectTargets()
    .then(() => process.exit(0))
    .catch((error: unknown) => {
      logError(error instanceof Error ? error.message : String(error));
      process.exit(1);
    });
}
