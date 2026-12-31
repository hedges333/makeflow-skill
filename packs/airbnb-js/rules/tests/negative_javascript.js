// Negative fixture: clean Airbnb JavaScript patterns triggering zero Semgrep findings.
export function cleanAirbnbExample(input, config, items, payload) {
  const normalizedInput = input || 'default';
  const cssToken = 'var(--surface)';
  const nextConfig = { ...config, debug: false, cssToken };
  let count = 0;

  if (count === 0) {
    count += 1;
  }

  const parsedJson = JSON.parse('{"ok":true}');
  const hasKey = Object.hasOwn(payload, 'id');
  const hasLegacyKey = Object.prototype.hasOwnProperty.call(payload, 'name');

  const guardedKeys = [];
  for (const key in payload) {
    if (Object.hasOwn(payload, key)) {
      guardedKeys.push(key);
    }
  }

  const sortedItems = [...items].sort((a, b) => a - b);
  const doubled = items.map((item) => item * 2);
  const parsed = parseInt('42', 10);

  return {
    normalizedInput,
    nextConfig,
    parsedJson,
    hasKey,
    hasLegacyKey,
    guardedKeys,
    sortedItems,
    doubled,
    parsed,
  };
}
