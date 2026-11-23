/**
 * Indian money formatting from integer paise. Pure integer maths (no float), Indian digit grouping
 * (lakh/crore): 12345678 paise -> "₹1,23,456.78". Does not rely on Intl, which varies by JS engine.
 */
export function groupIndian(intDigits: string): string {
  if (intDigits.length <= 3) return intDigits;
  const last3 = intDigits.slice(-3);
  let rest = intDigits.slice(0, -3);
  const parts: string[] = [];
  while (rest.length > 2) {
    parts.unshift(rest.slice(-2));
    rest = rest.slice(0, -2);
  }
  if (rest) parts.unshift(rest);
  return `${parts.join(",")},${last3}`;
}

export function formatPaise(paise: number | null | undefined, opts: { symbol?: boolean } = {}): string {
  if (paise === null || paise === undefined || !Number.isFinite(paise)) return "—";
  const symbol = opts.symbol ?? true;
  const neg = paise < 0;
  const abs = Math.abs(Math.trunc(paise));
  const rupees = Math.floor(abs / 100).toString();
  const p = (abs % 100).toString().padStart(2, "0");
  return `${neg ? "-" : ""}${symbol ? "₹" : ""}${groupIndian(rupees)}.${p}`;
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return iso;
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return `${Number(m[3])} ${months[Number(m[2]) - 1]} ${m[1]}`;
}

export function isOverdue(due: string | null | undefined, now = new Date()): boolean {
  if (!due) return false;
  const today = now.toISOString().slice(0, 10);
  return due.slice(0, 10) < today;
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}
