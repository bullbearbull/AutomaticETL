/**
 * Turns an `unknown` value into a string for display. Strings, numbers and
 * booleans keep the output `String()` gives them. An `Error` (a DOMException
 * included) gives its `message`; other objects are shown as JSON. A value
 * that cannot be written as JSON gives `fallback`.
 */
export function displayText(value: unknown, fallback = ''): string {
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  if (value instanceof Error) return value.message;
  if (typeof value === 'object' && value !== null) return jsonText(value, fallback);
  return fallback;
}

function jsonText(value: object, fallback: string): string {
  try {
    // Circular references throw; BigInt and undefined-valued roots give undefined.
    return JSON.stringify(value) ?? fallback;
  } catch {
    return fallback;
  }
}
