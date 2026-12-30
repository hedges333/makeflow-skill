"""Positive Semgrep fixture triggering Playwright Python fixed-sleep and networkidle rules."""


def run_flaky_dashboard_flow(page) -> None:
  """Demonstrates flaky networkidle waits and fixed wait_for_timeout sleeps."""
  page.goto("http://127.0.0.1:3000/dashboard", wait_until="networkidle")
  page.wait_for_load_state("networkidle")
  page.wait_for_load_state(state="networkidle", timeout=5000)
  page.wait_for_timeout(2500)
