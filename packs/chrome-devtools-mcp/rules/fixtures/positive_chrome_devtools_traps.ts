// Positive Semgrep fixture triggering Chrome DevTools wildcard bind and insecure cert rules.

export async function runUnsafeDevToolsSession(launcher: any): Promise<void> {
  await launcher.launch({ args: ["--remote-debugging-address=0.0.0.0"] });
  await launcher.launch({ args: ["--remote-debugging-address=::"] });
  await launcher.launch({ args: ["--remote-debugging-address=[::]"] });
  await launcher.launch({ args: ["--acceptInsecureCerts"] });
  await launcher.launch({ args: ["--accept-insecure-certs"] });
  await launcher.launch({ args: ["--ignore-certificate-errors"] });
  await launcher.launch({ ignoreHTTPSErrors: true });
  await launcher.launch({ acceptInsecureCerts: true });
}
