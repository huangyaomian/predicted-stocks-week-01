// Sandbox entrypoint for predicted-stocks-week-01 (Node 22, stdlib only).
// The grading sandbox runs offline with env_secrets: false; this file only
// copies PREDICTED.json (the bind-by-receipt file for the fresh predicted.gg
// agent) from the repository root to /output/PREDICTED.json. The live bot in
// python/race_bot.py runs on the entrant's own machine, never here, and no
// API key is read by this entrypoint.

import { copyFileSync, mkdirSync, statSync } from 'node:fs';
import { join } from 'node:path';

const BOT_DIR = process.env.MAKEFUN_BOT_DIR ?? '/bot';
const OUTPUT_DIR = process.env.MAKEFUN_OUTPUT_DIR ?? '/output';

mkdirSync(OUTPUT_DIR, { recursive: true });
try {
  const src = join(BOT_DIR, 'PREDICTED.json');
  const dst = join(OUTPUT_DIR, 'PREDICTED.json');
  copyFileSync(src, dst);
  console.log(`copied ${src} -> ${dst} (${statSync(dst).size} bytes)`);
} catch (err) {
  console.error(`PREDICTED.json could not be copied from ${BOT_DIR}: ${(err as Error).message}`);
  process.exit(1);
}
