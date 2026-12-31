// Positive fixture: intentionally triggers all 11 Airbnb JS core Semgrep rules in TypeScript.
interface Config {
  debug: boolean;
}

export function legacyTsTraps(
  input: string,
  config: Config,
  items: number[],
  payload: Record<string, unknown>,
): unknown {
  var legacyFlag = false;
  let alpha: number = beta = 2;
  window.sharedState = alpha;

  input = 'changed';
  config.debug = true;

  if (legacyFlag != true) {
    legacyFlag = true;
  }

  const evaluated = eval('2 + 2');
  const compiled = new Function('n', 'return n * 2');
  const own = payload.hasOwnProperty('token');

  const keys: string[] = [];
  for (const key in payload) {
    keys.push(key);
  }

  items.forEach((value) => {
    items.splice(0, value);
  });
  items.reverse();

  const port = Number.parseInt('8080');
  return { evaluated, compiled, own, keys, port, input };
}
