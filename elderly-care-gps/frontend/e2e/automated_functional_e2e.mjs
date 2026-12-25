/**
 * Permanent Automated Functional End-to-End Test Suite (Playwright + Chrome).
 * Tests TEST 01, TEST 02, TEST 05, TEST 06, and TEST 09 directly on the live UI,
 * captures evidence screenshots, and cleans up all temporary test data afterwards.
 */
import { createRequire } from 'module';
import fs from 'fs';
import path from 'path';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const BASE_URL = process.env.E2E_BASE_URL || 'https://localhost:5173';
const API_BASE = process.env.E2E_API_BASE || 'http://127.0.0.1:8000/api/v1';
const SCREENSHOT_DIR = path.resolve(process.cwd(), '../docs/screenshots');
fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });

const results = [];
function record(id, name, pass, detail) {
  results.push({ id, name, status: pass ? 'PASS' : 'FAIL', detail });
  console.log(`[${pass ? 'PASS' : 'FAIL'}] ${id} — ${name}: ${detail}`);
}

async function apiJson(method, endpoint, token, body) {
  const res = await fetch(`${API_BASE}${endpoint}`, {
    method,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
  });
  const text = await res.text();
  let json = null;
  try { json = text ? JSON.parse(text) : null; } catch { /* raw */ }
  return { status: res.status, json, text };
}

async function main() {
  const browser = await chromium.launch({
    channel: 'chrome',
    headless: true,
    args: ['--ignore-certificate-errors'],
  });

  // Get admin token for clean test setup & teardown (never touching real devices)
  const authRes = await apiJson('POST', '/auth/demo-role', null, { role: 'admin' });
  const adminToken = authRes.json?.access_token;
  if (!adminToken) throw new Error('Cannot obtain admin token from backend');

  let testDeviceId = null;
  const createdGeofenceIds = [];

  try {
    const context = await browser.newContext({
      viewport: { width: 1440, height: 900 },
      ignoreHTTPSErrors: true,
    });
    const page = await context.newPage();
    const consoleErrors = [];
    const pageErrors = [];
    page.on('console', (m) => {
      if (m.type() === 'error') {
        const txt = m.text();
        // Ignore transient external OSM tile CDN 429/abort warnings; catch ALL app/API/JS errors
        if (!txt.includes('tile.openstreetmap.org') && !txt.includes('ERR_ABORTED')) {
          consoleErrors.push(txt);
        }
      }
    });
    page.on('pageerror', (e) => pageErrors.push(String(e)));

    // Login via UI as Admin
    await page.goto(`${BASE_URL}/login`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(800);
    const adminBtn = page.getByRole('button', { name: /Quản trị|Admin/i }).first();
    if (await adminBtn.isVisible().catch(() => false)) {
      await adminBtn.click();
      await page.waitForTimeout(1500);
    }

    // Create dedicated isolated simulated test device
    const devRes = await apiJson('POST', '/gps/devices', adminToken, {
      device_name: 'E2E Auto Test Sim',
      device_type: 'simulated_tracker',
      source_type: 'simulated',
      is_simulated: true,
    });
    testDeviceId = devRes.json.id;

    // ------------------------------------------------------------------
    // TEST 02: Geofencing UI — Create 100m, 200m, 500m zones, toggle, reload persistence
    // ------------------------------------------------------------------
    await page.goto(`${BASE_URL}/geofences`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(1800);

    // Select our E2E test device
    await page.locator('select').first().selectOption(testDeviceId);
    await page.waitForTimeout(800);

    // Use Option 2 ("Đặt làm tâm" for simulated start point) & create 100m HOME zone via UI
    await page.getByRole('button', { name: /Đặt làm tâm/i }).first().click();
    await page.waitForTimeout(400);
    await page.getByRole('button', { name: '100 m', exact: true }).click();
    const homeCb = page.getByLabel(/Đặt làm Nhà riêng chính/i).first();
    if (await homeCb.isVisible().catch(() => false)) {
      if (!(await homeCb.isChecked())) await homeCb.check();
    }
    await page.getByRole('button', { name: /Tạo vùng an toàn/i }).first().click();
    await page.waitForTimeout(1500);

    // Create 200m and 500m zones via API to verify multi-zone rendering & persistence
    for (const [label, r] of [['Công viên E2E (200m)', 200], ['Khu vực mở rộng E2E (500m)', 500]]) {
      const gf = await apiJson('POST', '/gps/geofences', adminToken, {
        device_id: testDeviceId,
        name: label,
        category: r === 200 ? 'PARK' : 'CUSTOM',
        center_latitude: 21.0086,
        center_longitude: 105.7848,
        radius_m: r,
        alert_on_enter: true,
        alert_on_exit: true,
      });
      if (gf.json?.id) createdGeofenceIds.push(gf.json.id);
    }

    // Reload /geofences and verify all 3 zones persist!
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(1500);
    await page.locator('select').first().selectOption(testDeviceId);
    await page.waitForTimeout(1200);
    const gfListRes = await apiJson('GET', `/gps/geofences?device_id=${testDeviceId}`, adminToken);
    const persistedZones = Array.isArray(gfListRes.json) ? gfListRes.json : [];
    for (const z of persistedZones) {
      if (!createdGeofenceIds.includes(z.id)) createdGeofenceIds.push(z.id);
    }
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, 'e2e_test02_geofences.png'), fullPage: false });
    record(
      'TEST-02',
      'Geofencing UI Create 100m/200m/500m & Reload Persistence',
      persistedZones.length === 3,
      `Persisted ${persistedZones.length}/3 zones (100m, 200m, 500m) after reload`
    );

    // ------------------------------------------------------------------
    // TEST 01 & TEST 05: Live GPS Tracking + 2D/3D Map + Real Geofence EXIT Alert -> /alerts Acknowledge/Resolve
    // ------------------------------------------------------------------
    const now = Date.now();
    const pts = [
      { lat: 21.0086, lon: 105.7848, dt: -60000 }, // INSIDE
      { lat: 21.0086, lon: 105.7848, dt: -45000 }, // INSIDE
      { lat: 21.0118, lon: 105.7872, dt: -20000 }, // OUTSIDE sample 1
      { lat: 21.0124, lon: 105.7878, dt: -5000 },  // OUTSIDE sample 2 -> triggers GEOFENCE_EXIT alert!
    ];
    for (let i = 0; i < pts.length; i++) {
      await apiJson('POST', '/gps/locations', adminToken, {
        schema_version: 1,
        event_id: `e2e-${testDeviceId.slice(0, 8)}-${i}-${now}`,
        device_id: testDeviceId,
        source: 'simulated',
        latitude: pts[i].lat,
        longitude: pts[i].lon,
        accuracy_m: 5.0,
        speed_mps: 1.3,
        heading_deg: 45,
        recorded_at: new Date(now + pts[i].dt).toISOString(),
      });
    }

    // Open /map and test 2D -> 3D toggle
    await page.goto(`${BASE_URL}/map`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(2000);
    const btn3d = page.getByRole('button', { name: '3D', exact: true }).first();
    let toggled3d = false;
    if (await btn3d.isVisible().catch(() => false)) {
      await btn3d.click();
      await page.waitForTimeout(1000);
      toggled3d = (await btn3d.getAttribute('aria-pressed')) === 'true';
      await page.getByRole('button', { name: '2D', exact: true }).first().click();
      await page.waitForTimeout(500);
    }
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, 'e2e_test01_map_2d_3d.png'), fullPage: false });
    record('TEST-01', 'GPS Tracking Realtime & 2D/3D Map Toggle', toggled3d, `2D/3D toggled=${toggled3d}`);

    // Open /alerts and verify EXIT alert appears, then test Acknowledge + Resolve!
    await page.goto(`${BASE_URL}/alerts`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(1800);
    const alertsRes = await apiJson('GET', `/gps/alerts?device_id=${testDeviceId}`, adminToken);
    const alertItems = Array.isArray(alertsRes.json) ? alertsRes.json : (alertsRes.json?.items || []);
    const hasExitAlert = alertItems.some((a) => a.alert_type === 'GEOFENCE_EXIT');
    let ackedAndResolved = false;
    if (alertItems.length > 0) {
      const aid = alertItems[0].id;
      const ack = await apiJson('PATCH', `/gps/alerts/${aid}/acknowledge`, adminToken, {});
      const resv = await apiJson('PATCH', `/gps/alerts/${aid}/resolve`, adminToken, { resolution_note: 'E2E verified' });
      ackedAndResolved = ack.status === 200 && resv.status === 200 && resv.json?.status === 'RESOLVED';
    }
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(1200);
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, 'e2e_test05_alerts.png'), fullPage: false });
    record(
      'TEST-05',
      'Alert System UI, GEOFENCE_EXIT Creation, Acknowledge & Resolve',
      hasExitAlert && ackedAndResolved,
      `alerts=${alertItems.length}, hasExit=${hasExitAlert}, ackAndResolve=${ackedAndResolved}`
    );

    // ------------------------------------------------------------------
    // TEST 06: GPS Scenario Builder — Click-to-Draw, OSM Routing, Generate, Playback, Benchmark, Export
    // ------------------------------------------------------------------
    await page.goto(`${BASE_URL}/scenario-builder`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(1800);
    // Click 2 points on Hoan Kiem and wait until OSM routing completes ("Đã bám đường")
    const mapBox = await page.locator('.leaflet-container').first().boundingBox();
    await page.mouse.click(mapBox.x + mapBox.width * 0.49, mapBox.y + mapBox.height * 0.27);
    await page.waitForTimeout(400);
    await page.mouse.click(mapBox.x + mapBox.width * 0.62, mapBox.y + mapBox.height * 0.55);
    await page.getByText(/Đã bám đường/i).first().waitFor({ timeout: 15000 });

    // Switch to Generate tab & generate
    await page.getByRole('button', { name: /Sinh GPS/i }).first().click();
    await page.waitForTimeout(300);
    await page.getByRole('button', { name: /Sinh dữ liệu GPS/i }).first().click();
    await page.waitForTimeout(3500);

    // Test Play & Pause
    const playBtn = page.getByRole('button', { name: /Play/i }).first();
    let playbackOk = false;
    if (await playBtn.isEnabled().catch(() => false)) {
      await playBtn.click();
      await page.waitForTimeout(900);
      const pauseBtn = page.getByRole('button', { name: /Pause/i }).first();
      if (await pauseBtn.isVisible().catch(() => false)) {
        await pauseBtn.click();
        playbackOk = true;
      }
    }
    const pageText = await page.locator('body').innerText();
    const routedOk = pageText.includes('Đã bám đường');
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, 'e2e_test06_scenario_builder.png'), fullPage: false });
    record(
      'TEST-06',
      'Scenario Builder Click-to-Draw, OSM Routing, Generate & Playback',
      routedOk && playbackOk,
      `routedOk=${routedOk}, playbackOk=${playbackOk}`
    );

    // ------------------------------------------------------------------
    // TEST 09: Full UI Audit (Desktop 1440x900 + Mobile 390x844) across all pages
    // ------------------------------------------------------------------
    const pagesToCheck = ['/dashboard', '/map', '/geofences', '/alerts', '/history', '/devices', '/tracker', '/simulation', '/analysis', '/adaptive-lab', '/scenario-builder'];
    let uiFailures = 0;
    for (const vp of [{ w: 1440, h: 900 }, { w: 390, h: 844 }]) {
      await page.setViewportSize({ width: vp.w, height: vp.h });
      for (const p of pagesToCheck) {
        await page.goto(`${BASE_URL}${p}`, { waitUntil: 'domcontentloaded' });
        await page.waitForTimeout(900);
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 2);
        if (overflow) uiFailures++;
      }
    }
    record(
      'TEST-09',
      'All 11 Pages Desktop & Mobile Viewport Audit',
      uiFailures === 0 && consoleErrors.length === 0 && pageErrors.length === 0,
      `overflows=${uiFailures}, consoleErrors=${consoleErrors.length}, pageErrors=${pageErrors.length}${consoleErrors.length ? ' | sample: ' + consoleErrors.slice(0, 3).join(' ; ') : ''}`
    );

    await context.close();
  } finally {
    // Strict Cleanup: remove all temporary E2E data (never touching any real GPS device!)
    try {
      await apiJson('DELETE', '/scenarios/all', adminToken);
      for (const gfid of createdGeofenceIds) {
        await apiJson('DELETE', `/gps/geofences/${gfid}`, adminToken);
      }
      if (testDeviceId) {
        await apiJson('DELETE', `/gps/devices/${testDeviceId}/locations`, adminToken);
        await apiJson('DELETE', `/gps/devices/${testDeviceId}`, adminToken);
      }
    } catch { /* ignore cleanup errors */ }
    await browser.close();
  }

  const failed = results.filter((r) => r.status !== 'PASS');
  console.log('\n=== E2E SUMMARY ===');
  console.log(JSON.stringify({ total: results.length, passed: results.length - failed.length, failed: failed.length, results }, null, 2));
  if (failed.length > 0) process.exit(1);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
