var legacyFlag = 1;

namespace LegacyHelpers {
  export function formatValue(input: any): string {
    const coerced = input == 42 ? "yes" : "no";
    const forced = (coerced as unknown as { label: string }).label;
    return forced;
  }
}
