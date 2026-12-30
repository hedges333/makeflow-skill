// Positive Semgrep fixture triggering Playwright fixed-sleep and networkidle rules.

export async function runFlakyDashboardFlow(page: any): Promise<void> {
  await page.goto("http://127.0.0.1:3000/dashboard", { waitUntil: "networkidle" });
  await page.goto("http://127.0.0.1:3000/settings", { timeout: 10000, waitUntil: "networkidle" });
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(2500);
}
