export function containsNonFiniteNumber(value: unknown): boolean {
  if (typeof value === "number") {
    return !Number.isFinite(value);
  }
  if (value === null || typeof value !== "object") {
    return false;
  }
  for (const key in value) {
    if (
      Object.prototype.hasOwnProperty.call(value, key) &&
      containsNonFiniteNumber(Reflect.get(value, key))
    ) {
      return true;
    }
  }
  return false;
}
