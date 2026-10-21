/** Pure helpers for the optional pricing settings (pricing is outside the takeoff scope). */

/** `costs` with `code` set to `value`, or removed when blank / zero ("not priced"). */
export function withPrice(
  costs: Readonly<Record<string, number>>,
  code: string,
  value: number | null,
): Record<string, number> {
  const next = { ...costs };
  if (value === null || !(value > 0)) delete next[code];
  else next[code] = value;
  return next;
}
