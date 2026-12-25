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
  const caregiverBtn = page.getByRole('button', { name: /Người thân|Caregiver/i }).first();
  if (await caregiverBtn.isVisible({ timeout: 5000 }).catch(() => false)) {
    await caregiverBtn.click();
    await page.waitForURL(/\/dashboard/, { timeout: 10000 });
  }

  await page.goto(`${BASE_URL}/routine`, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('text=Thói quen & Lịch trình', { timeout: 15000 });
  await page.waitForSelector('text=Bản đồ Địa điểm & Tuyến đường quen thuộc', { timeout: 15000 });
  await page.waitForTimeout(1800);

  await page.screenshot({
    path: path.join(shotsDir, 'phase7_routine_desktop.png'),
    fullPage: true,
  });
  console.log('PASS: /routine Desktop screenshot saved.');

  // Click Settings tab to verify Option B settings UI
  await page.getByRole('button', { name: /Cài đặt cảnh báo/i }).click();
  await page.waitForSelector('text=Nguyên tắc Phương án B', { timeout: 10000 });
  await page.waitForTimeout(400);

  // Mobile iPhone viewport check
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(600);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth
  );
  console.log(`Mobile horizontal overflow: ${overflow}px`);
  await page.screenshot({
    path: path.join(shotsDir, 'phase7_routine_iphone.png'),
    fullPage: false,
  });
  console.log('PASS: /routine Mobile iPhone screenshot saved.');

  if (errors.length > 0 || overflow > 2) {
    console.error('Errors/overflow:', { errors, overflow });
    process.exitCode = 1;
  } else {
    console.log('ALL PHASE 7 E2E CHECKS PASSED WITH 0 CONSOLE ERRORS.');
  }
} finally {
  await browser.close();
}
