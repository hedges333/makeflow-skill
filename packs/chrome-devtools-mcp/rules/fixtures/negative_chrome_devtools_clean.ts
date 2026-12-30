// Negative Semgrep fixture demonstrating isolated loopback Chrome DevTools launch options.
// Never pass --remote-debugging-address=0.0.0.0 or --remote-debugging-address=:: in production.

export async function runSafeDevToolsSession(
  launcher: any,
  tempProfileDir: string,
): Promise<void> {
  await launcher.launch({
    args: [
      "--remote-debugging-port=9222",
      "--remote-debugging-address=127.0.0.1",
      "--remote-debugging-address=::1",
      "--remote-debugging-address=[::1]",
      "--remote-debugging-address=::ffff:127.0.0.1",
      `--user-data-dir=${tempProfileDir}`,
    ],
    ignoreHTTPSErrors: false,
    acceptInsecureCerts: false,
  });
}
