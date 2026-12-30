# Target 40 Critic Rubric: Playwright MCP Scar Pack

Apply this original MIT rubric alongside Makeflow's Six Pillars Adversarial Review whenever `playwright-mcp` is active.

## Playwright and MCP Verification Checklist

1. **Accessibility Snapshots and Scoped Locators**: Confirm flows use `browser_snapshot` and role or label locators (`SCAR-PACK-PLAYWRIGHT-0001`, `0002`). Reject raw HTML DOM dumps and scope SPA queries to active landmarks (`SCAR-PACK-PLAYWRIGHT-0003`).
2. **Deterministic Synchronization**: Reject fixed sleeps (`waitForTimeout`, `wait_for_timeout`) and `networkidle` waits (`SCAR-PACK-PLAYWRIGHT-0004`, `0005`). Confirm actions pair with auto-waiting assertions, `browser_wait_for`, or concurrent `waitForResponse`/`expect_response` waiters (`SCAR-PACK-PLAYWRIGHT-0006`).
3. **Iframes, Shadow DOM, and Stale Refs**: Confirm nested iframe lookups use `frameLocator` or `frame_locator` (`SCAR-PACK-PLAYWRIGHT-0007`). Reject XPath inside Shadow DOM (`SCAR-PACK-PLAYWRIGHT-0008`). Confirm MCP flows call `browser_snapshot` again after navigation or hydration (`SCAR-PACK-PLAYWRIGHT-0009`).
4. **Session Isolation, Secrets, and Production Safety**: Confirm isolated ephemeral contexts via `--isolated` or fresh `newContext()` (`SCAR-PACK-PLAYWRIGHT-0010`). Block unapproved writes on live production apps (`SCAR-PACK-PLAYWRIGHT-0011`). Confirm `storageState` files stay gitignored and secrets stay redacted (`SCAR-PACK-PLAYWRIGHT-0012`).
5. **Visual, Console, and Process Hygiene (`#383`)**: Pair `browser_console_messages` and `browser_network_requests` with screenshots inspected via `read_file` (`SCAR-PACK-PLAYWRIGHT-0013`). Confirm every exit path closes browser contexts cleanly (`SCAR-PACK-PLAYWRIGHT-0014`).
