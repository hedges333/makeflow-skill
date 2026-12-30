// Positive JavaScript Semgrep fixture triggering Playwright fixed-sleep and networkidle rules.

async function runFlakyDashboardFlowJs(page) {
  await page.goto("http://127.0.0.1:3000/dashboard", { waitUntil: "networkidle", timeout: 5000 });
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(1500);
}

module.exports = { runFlakyDashboardFlowJs };
