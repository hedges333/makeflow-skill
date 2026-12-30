// Negative Semgrep fixture demonstrating clean Playwright waits and role locators.

export async function runDeterministicDashboardFlow(
  page: any,
  expect: any,
): Promise<void> {
  await page.goto("http://127.0.0.1:3000/dashboard", { waitUntil: "domcontentloaded" });
  const heading = page.getByRole("heading", { name: "Dashboard" });
  await expect(heading).toBeVisible();

  await Promise.all([
    page.waitForResponse("**/api/v1/summary"),
    page.getByRole("button", { name: "Refresh" }).click(),
  ]);
}
