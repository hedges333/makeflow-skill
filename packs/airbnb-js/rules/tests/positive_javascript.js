// Positive fixture: intentionally triggers all 11 Airbnb JS core Semgrep rules.
export function legacyTraps(input, config, items, payload) {
  var legacyCount = 0;
  const first = second = 1;
  globalThis.leakedCache = first;

  input = 'rewritten';
  config.debug = true;

  if (legacyCount == '0') {
    legacyCount += 1;
  }

  const evalResult = eval('1 + 1');
  const dynamicFn = new Function('x', 'return x + 1');
  const hasKey = payload.hasOwnProperty('id');

  const collected = [];
  for (const key in payload) {
    collected.push(key);
  }

  items.forEach((item) => {
    items.push(item);
  });
  items.sort((a, b) => a - b);

  const parsed = parseInt('42');
  return { evalResult, dynamicFn, hasKey, collected, parsed, input };
}
