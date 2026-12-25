import { chromium } from 'playwright';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const shotsDir = path.resolve(__dirname, '../../docs/screenshots');
const BASE_URL = 'https://localhost:5173';

const browser = await chromium.launch({ headless: true, channel: 'chrome' });
const context = await browser.newContext({
  ignoreHTTPSErrors: true,
  viewport: { width: 1440, height: 900 },
});
const page = await context.newPage();

const errors = [];
page.on('pageerror', (err) => errors.push(`PAGEERROR: ${err.message}`));
page.on('console', (msg) => {
  if (msg.type() === 'error') {
    const text = msg.text();
    if (!text.includes('tiles.openfreemap.org')) {
      errors.push(`CONSOLE_ERROR: ${text}`);
    }
  }
});

try {
  await page.goto(BASE_URL, { waitUntil: 'domcontentloaded' });
  const adminBtn = page.getByRole('button', { name: /Admin|Quản trị/i }).first();
  if (await adminBtn.isVisible({ timeout: 5000 }).catch(() => false)) {
    await adminBtn.click();
    await page.waitForURL(/\/dashboard/, { timeout: 10000 });
  }

  await page.goto(`${BASE_URL}/routine-testing-lab`, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('text=Routine Testing Lab', { timeout: 15000 });
  await page.waitForSelector('text=PROFILE_001', { timeout: 15000 });
  await page.waitForTimeout(1000);

  // Switch to Tab 5 Evaluation (already has 3 benchmark runs from our 30-day run!)
  await page.getByRole('button', { name: /5\. Evaluation/i }).click();
  await page.waitForSelector('text=Default (Option B - 60m)', { timeout: 15000 });
  await page.waitForTimeout(800);

  await page.screenshot({
    path: path.join(shotsDir, 'phase8_lab_evaluation_desktop.png'),
    fullPage: true,
  });
  console.log('PASS: /routine-testing-lab Evaluation Desktop screenshot saved.');

  // Switch to Tab 3 Simulation Playback
  await page.getByRole('button', { name: /3\. Simulation/i }).click();
  await page.waitForSelector('text=Run Entire Scenario', { timeout: 10000 });
  await page.waitForTimeout(1500);
  await page.screenshot({
    path: path.join(shotsDir, 'phase8_lab_simulation_desktop.png'),
    fullPage: false,
  });
  console.log('PASS: /routine-testing-lab Simulation Desktop screenshot saved.');

  // Mobile iPhone viewport check
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(600);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth
  );
  console.log(`Mobile horizontal overflow: ${overflow}px`);
  await page.screenshot({
    path: path.join(shotsDir, 'phase8_lab_iphone.png'),
    fullPage: false,
  });
  console.log('PASS: /routine-testing-lab Mobile iPhone screenshot saved.');

  if (errors.length > 0 || overflow > 2) {
    console.error('Errors/overflow:', { errors, overflow });
    process.exitCode = 1;
  } else {
    console.log('ALL PHASE 8 E2E CHECKS PASSED WITH 0 CONSOLE ERRORS.');
  }
} finally {
  await browser.close();
}
