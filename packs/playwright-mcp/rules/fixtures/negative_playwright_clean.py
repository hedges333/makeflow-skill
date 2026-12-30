"""Negative Semgrep fixture demonstrating clean Playwright Python waits and role locators."""


def run_deterministic_dashboard_flow(page, expect) -> None:
  """Uses role locators, web-first expect assertions, and targeted expect_response."""
  page.goto("http://127.0.0.1:3000/dashboard", wait_until="domcontentloaded")
  heading = page.get_by_role("heading", name="Dashboard")
  expect(heading).to_be_visible()

  with page.expect_response("**/api/v1/summary"):
    page.get_by_role("button", name="Refresh").click()
