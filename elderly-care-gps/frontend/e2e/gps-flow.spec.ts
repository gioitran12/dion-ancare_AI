import { expect, test } from '@playwright/test';

test('End-to-end GPS Simulation -> Backend -> Dashboard WebSocket -> History -> CSV', async ({ page }) => {
  // 1. Select Caregiver role on Home page (1-click demo role picker)
  await page.goto('/');
  await page.getByRole('button', { name: /Người thân \(Caregiver\)/i }).click();
  await expect(page).toHaveURL(/\/dashboard/, { timeout: 10000 });

  // 2. Navigate to Simulation Mode and create a simulated device
  await page.goto('/simulation');
  await expect(page.getByText(/SIMULATION MODE/i)).toBeVisible();
  await page.getByRole('button', { name: '+ Tạo mới' }).click();
  await expect(page.getByText(/Đã tạo thiết bị mô phỏng mới/i)).toBeVisible({ timeout: 10000 });

  // 3. Start simulation and wait for points to be ingested
  await page.getByRole('button', { name: 'Bắt đầu' }).click();
  await expect(page.getByText(/Đã gửi: [1-9]/)).toBeVisible({ timeout: 15000 });

  // 4. Test outlier injection and duplicate injection
  await page.getByRole('button', { name: /Tiêm điểm GPS nhảy bất thường/i }).click();
  await expect(page.getByText(/ĐIỂM NHẢY/i)).toBeVisible({ timeout: 10000 });

  await page.getByRole('button', { name: /Mô phỏng gửi trùng event_id/i }).click();
  await expect(page.getByText(/TRÙNG \(idempotent\)/i)).toBeVisible({ timeout: 10000 });

  // 5. Test offline simulation & reconnect batch sync
  await page.getByRole('button', { name: /Giả lập mất kết nối mạng/i }).click();
  await expect(page.getByText(/Chờ đồng bộ: [1-9]/)).toBeVisible({ timeout: 10000 });
  await page.getByRole('button', { name: /Khôi phục kết nối/i }).click();
  await expect(page.getByText(/Đồng bộ thành công/i)).toBeVisible({ timeout: 10000 });

  // Stop simulation
  await page.getByRole('button', { name: 'Dừng', exact: true }).click();

  // 6. Verify Dashboard shows WebSocket connected & map rendered
  await page.goto('/dashboard');
  await expect(page.getByTestId('gps-map-container')).toBeVisible();
  await expect(page.getByText(/Thời gian thực/i)).toBeVisible({ timeout: 10000 });

  // 7. Verify History page shows records and CSV export button works
  await page.goto('/history');
  await expect(page.getByText(/Danh sách bản ghi GPS/i)).toBeVisible();
  await expect(page.getByRole('button', { name: /Xuất CSV/i })).toBeEnabled();
});
