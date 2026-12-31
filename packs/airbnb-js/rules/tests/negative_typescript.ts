// Negative fixture: clean Airbnb TypeScript patterns triggering zero Semgrep findings.
interface Config {
  debug: boolean;
}

export function cleanTsExample(
  input: string,
  config: Config,
  items: readonly number[],
  payload: Record<string, unknown>,
) {
  const safeInput = input.trim();
  const cssToken = 'var(--surface)';
  const nextConfig: Config = { ...config, debug: false };
  const isReady = safeInput !== '' && cssToken !== '';

  const own = Object.prototype.hasOwnProperty.call(payload, 'token');
  const keys: string[] = [];
  for (const key in payload) {
    if (Object.prototype.hasOwnProperty.call(payload, key)) {
      keys.push(key);
    }
  }

  const reversed = [...items].reverse();
  const port = Number.parseInt('8080', 10);

  return { safeInput, nextConfig, isReady, own, keys, reversed, port };
}
