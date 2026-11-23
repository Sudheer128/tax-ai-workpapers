/**
 * Money helpers. The API sends money as integer paise (1 rupee = 100 paise).
 * Rules (CONVENTIONS.md "Money"): never use floating point for money arithmetic.
 * All arithmetic here is done on BigInt; formatting is pure string work.
 */

/** Integer paise as received from the API (number), or a bigint / integer string. */
export type PaiseLike = number | bigint | string;

const INT_RE = /^-?\d+$/;

/** Convert an integer-paise value to bigint. Throws on non-integers (e.g. 12.5) so float money is caught early. */
export function toBigPaise(v: PaiseLike): bigint {
  if (typeof v === "bigint") return v;
  if (typeof v === "number") {
    if (!Number.isInteger(v)) throw new RangeError(`paise must be an integer, got ${v}`);
    if (!Number.isSafeInteger(v)) throw new RangeError(`paise value ${v} is outside the safe integer range`);
    return BigInt(v);
  }
  const s = v.trim();
  if (!INT_RE.test(s)) throw new RangeError(`paise must be an integer string, got "${v}"`);
  return BigInt(s);
}

/** bigint paise → JS number, refusing values that cannot be represented exactly. */
export function toNumberPaise(v: bigint): number {
  const n = Number(v);
  if (!Number.isSafeInteger(n)) throw new RangeError(`paise value ${v} is outside the safe integer range`);
  return n;
}

/** Indian digit grouping: last 3 digits, then groups of 2 ("12345678" → "1,23,45,678"). */
export function groupIndian(digits: string): string {
  if (digits.length <= 3) return digits;
  const last3 = digits.slice(-3);
  let rest = digits.slice(0, -3);
  const parts: string[] = [];
  while (rest.length > 2) {
    parts.unshift(rest.slice(-2));
    rest = rest.slice(0, -2);
  }
  if (rest) parts.unshift(rest);
  return `${parts.join(",")},${last3}`;
}

export interface FormatINROptions {
  /** Prefix "₹" (default true). */
  symbol?: boolean;
  /** How to show negatives: "-₹1,000.00" (minus, default) or "(₹1,000.00)" (accounting). */
  negative?: "minus" | "paren";
  /** Show paise decimals (default true). */
  decimals?: boolean;
  /** Always show a sign for positives ("+₹10.00"); useful for differences. */
  plusSign?: boolean;
}

/** Format integer paise as Indian rupees: 12345678 → "₹1,23,456.78". */
export function formatINR(paise: PaiseLike | null | undefined, opts: FormatINROptions = {}): string {
  if (paise === null || paise === undefined || paise === "") return "—";
  const { symbol = true, negative = "minus", decimals = true, plusSign = false } = opts;
  const v = toBigPaise(paise);
  const neg = v < 0n;
  const abs = neg ? -v : v;
  const rupees = abs / 100n;
  const p = abs % 100n;
  let body = groupIndian(rupees.toString());
  if (decimals) body += "." + p.toString().padStart(2, "0");
  const withSym = (symbol ? "₹" : "") + body;
  if (neg) return negative === "paren" ? `(${withSym})` : `-${withSym}`;
  return plusSign && v > 0n ? `+${withSym}` : withSym;
}

/**
 * Short form for dashboards: ₹1.23 L (lakh = 1,00,000) / ₹4.56 Cr (crore = 1,00,00,000).
 * Rounds half away from zero to 2 decimals using integer arithmetic only.
 */
export function formatINRShort(paise: PaiseLike | null | undefined): string {
  if (paise === null || paise === undefined || paise === "") return "—";
  const v = toBigPaise(paise);
  const neg = v < 0n;
  const abs = neg ? -v : v;
  const LAKH = 100000n * 100n;
  const CRORE = 10000000n * 100n;
  let unit = "";
  let divisor = 0n;
  if (abs >= CRORE) [unit, divisor] = [" Cr", CRORE];
  else if (abs >= LAKH) [unit, divisor] = [" L", LAKH];
  if (!divisor) return formatINR(v, { decimals: abs % 100n !== 0n });
  const scaled = (abs * 100n + divisor / 2n) / divisor; // value × 100, rounded
  const whole = scaled / 100n;
  const frac = (scaled % 100n).toString().padStart(2, "0");
  return `${neg ? "-" : ""}₹${groupIndian(whole.toString())}.${frac}${unit}`;
}

/**
 * Parse a rupee amount typed by a person into integer paise.
 * Accepts "1,23,456.78", "₹ 1,23,456.78", "Rs. 500", "INR 10.5", "(1,000.00)" (negative), "-250".
 * Returns null for empty input; throws RangeError for malformed input or more than 2 decimals.
 */
export function parseINR(text: string): number | null {
  let s = text.trim();
  if (!s) return null;
  let neg = false;
  if (s.startsWith("(") && s.endsWith(")")) {
    neg = true;
    s = s.slice(1, -1).trim();
  }
  s = s.replace(/^(₹|rs\.?|inr)\s*/i, "").replace(/\s+/g, "");
  if (s.startsWith("-")) {
    neg = !neg;
    s = s.slice(1);
  }
  s = s.replace(/^(₹|rs\.?|inr)/i, "");
  if (!/^\d{1,3}(,\d{2,3})*(\.\d{0,2})?$|^\d+(\.\d{0,2})?$/.test(s)) {
    throw new RangeError(`not a valid rupee amount: "${text}"`);
  }
  const [intPart, fracPart = ""] = s.replace(/,/g, "").split(".");
  const paise = BigInt(intPart || "0") * 100n + BigInt((fracPart + "00").slice(0, 2));
  return toNumberPaise(neg ? -paise : paise);
}

/** Exact sum of paise values. */
export function sumPaise(values: Iterable<PaiseLike | null | undefined>): number {
  let total = 0n;
  for (const v of values) if (v !== null && v !== undefined && v !== "") total += toBigPaise(v);
  return toNumberPaise(total);
}

/** a − b in paise, exactly. */
export function diffPaise(a: PaiseLike, b: PaiseLike): number {
  return toNumberPaise(toBigPaise(a) - toBigPaise(b));
}

/** Signed paise for a transaction: credits positive, debits negative (direction dr | cr). */
export function signedPaise(amount: PaiseLike, direction: "dr" | "cr" | string): number {
  const v = toBigPaise(amount);
  return toNumberPaise(direction === "dr" ? -v : v);
}
