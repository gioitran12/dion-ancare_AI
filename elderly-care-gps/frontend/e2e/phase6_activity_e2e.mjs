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
    // Ignore benign tile/font network errors in headless offline environments
    if (!text.includes('tiles.openfreemap.org')) {
      errors.push(`CONSOLE_ERROR: ${text}`);
    }
  }
});

try {
  // 1. Open Home & quick-login as Caregiver
  await page.goto(BASE_URL, { waitUntil: 'networkidle' });
  const caregiverBtn = page.getByRole('button', { name: /Người thân|Caregiver/i }).first();
  if (await caregiverBtn.isVisible().catch(() => false)) {
    await caregiverBtn.click();
    await page.waitForURL(/\/dashboard/, { timeout: 10000 });
  } else {
    await page.goto(`${BASE_URL}/dashboard`, { waitUntil: 'networkidle' });
  }

  // 2. Verify Dashboard Activity Card
  await page.waitForSelector('text=Hoạt động hiện tại', { timeout: 10000 });
  await page.waitForTimeout(1500);
  await page.screenshot({
    path: path.join(shotsDir, 'phase6_dashboard_activity.png'),
    fullPage: false,
  });
  console.log('PASS: Dashboard realtime Activity card rendered & screenshot saved.');

  // 3. Navigate to /activity (Desktop 1440x900)
  await page.goto(`${BASE_URL}/activity`, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('text=Hoạt động hằng ngày', { timeout: 15000 });

  // Switch date to 2026-12-14 where real iPhone trip & Stay Points exist
  const dateInput = page.locator('input[type="date"]').first();
  await dateInput.fill('2026-12-14');
  await page.waitForTimeout(2000);

  await page.waitForSelector('text=Phân bố chuyển động trong ngày', { timeout: 10000 });
  await page.waitForSelector('text=Phân bố vị trí', { timeout: 10000 });
  await page.waitForSelector('text=Dòng thời gian hoạt động', { timeout: 10000 });
  await page.waitForSelector('text=Tóm tắt hoạt động 7 ngày gần nhất', { timeout: 10000 });

  await page.screenshot({
    path: path.join(shotsDir, 'phase6_activity_desktop.png'),
    fullPage: true,
  });
  console.log('PASS: /activity Desktop rendered with real iPhone date 2026-12-14 & screenshot saved.');

  // 4. iPhone Mobile Viewport (390x844)
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(800);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth
  );
  console.log(`Mobile horizontal overflow: ${overflow}px`);
  await page.screenshot({
    path: path.join(shotsDir, 'phase6_activity_iphone.png'),
    fullPage: false,
  });
  console.log('PASS: /activity Mobile iPhone viewport screenshot saved.');

  if (errors.length > 0) {
    console.error('Console/Page errors detected:', errors);
    process.exitCode = 1;
  } else {
    console.log('ALL PHASE 6 E2E CHECKS PASSED WITH 0 CONSOLE ERRORS.');
  }
} finally {
  await browser.close();
}
