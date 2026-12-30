export interface LabelledValue {
  readonly label: string;
}

function isLabelledValue(input: unknown): input is LabelledValue {
  return (
    typeof input === "object" &&
    input != null &&
    "label" in input &&
    typeof (input as { label?: unknown }).label === "string"
  );
}

export function formatValue(input: unknown): string {
  const defaultLabel = "missing";
  let result = defaultLabel;
  if (isLabelledValue(input) && input.label !== "") {
    result = input.label;
  }
  return result;
}
