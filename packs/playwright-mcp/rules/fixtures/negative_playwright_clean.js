// Negative JavaScript Semgrep fixture demonstrating clean Playwright waits and role locators.

async function runDeterministicDashboardFlowJs(page, expect) {
  await page.goto("http://127.0.0.1:3000/dashboard", { waitUntil: "domcontentloaded", timeout: 5000 });
  const heading = page.getByRole("heading", { name: "Dashboard" });
  await expect(heading).toBeVisible();

  await Promise.all([
    page.waitForResponse("**/api/v1/summary"),
    page.getByRole("button", { name: "Refresh" }).click(),
  ]);
}

module.exports = { runDeterministicDashboardFlowJs };
