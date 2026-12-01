import { access } from 'node:fs/promises';
import { createInterface } from 'node:readline/promises';

import { generateReport } from './aggregator.js';
import { collectTargets } from './collector.js';
import { TARGETS_FILE_PATH, logError, logInfo } from './config.js';
import { scrapeTargets } from './scraper.js';

type RunMode = 'resume' | 'fresh';

async function hasPreviousRun(): Promise<boolean> {
  try {
    await access(TARGETS_FILE_PATH);
    return true;
  } catch {
    return false;
  }
}

/**
 * --fresh / --resume decide explicitly. Without either flag, an interactive terminal is asked every time
 * when a previous run exists; non-interactive runs (CI, pipes) default to resuming.
 */
async function chooseRunMode(cliArguments: string[]): Promise<RunMode> {
  if (cliArguments.includes('--fresh')) return 'fresh';
  if (cliArguments.includes('--resume')) return 'resume';
  if (!(await hasPreviousRun()) || !process.stdin.isTTY) return 'resume';

  const prompt = createInterface({ input: process.stdin, output: process.stdout });
  try {
    const answer = await prompt.question(
      'A previous run exists in output/.\n  [r] Resume — keep collected targets and scraped sites, only fill in what is missing\n  [f] Fresh  — search and scrape everything again (nothing is reused)\nChoice (r/f) [r]: ',
    );
    return answer.trim().toLowerCase().startsWith('f') ? 'fresh' : 'resume';
  } finally {
    prompt.close();
  }
}

async function runPipeline(): Promise<void> {
  const cliArguments = process.argv.slice(2);
  const shouldSkipCollect = cliArguments.includes('--skip-collect');
  const runMode = await chooseRunMode(cliArguments);
  const isFreshRun = runMode === 'fresh';
  const pipelineStartedAtMs = Date.now();
  logInfo(`Run mode: ${runMode}`);

  if (shouldSkipCollect) {
    logInfo('Step 1/3 — collect: skipped (--skip-collect), using existing output/targets.json');
  } else {
    logInfo('Step 1/3 — collecting targets from Google Places');
    await collectTargets({ isPlanOnly: false, isFreshRun });
  }

  logInfo('Step 2/3 — scraping & analyzing websites');
  await scrapeTargets({ shouldForceRescrape: isFreshRun, isFreshRun, categoryFilter: null, domainFilter: null });

  logInfo('Step 3/3 — aggregating benchmark report');
  await generateReport();

  logInfo(`Pipeline finished in ${Math.round((Date.now() - pipelineStartedAtMs) / 1000)}s`);
}

runPipeline()
  .then(() => process.exit(0))
  .catch((error: unknown) => {
    logError(error instanceof Error ? error.message : String(error));
    process.exit(1);
  });
