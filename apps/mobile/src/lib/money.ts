/**
 * Money is integer paise everywhere. Formatting comes from @taxai/shared-ts (integer/BigInt maths,
 * Indian lakh/crore grouping: 12345678 paise -> "₹1,23,456.78"), so web and mobile print the same.
 */
import { formatINR, type FormatINROptions } from "@taxai/shared-ts";

export { formatINR, groupIndian } from "@taxai/shared-ts";
export { formatBytes, formatDate, isOverdue } from "./format";

export function formatPaise(paise: number | null | undefined, opts: FormatINROptions = {}): string {
  if (paise === null || paise === undefined || !Number.isFinite(paise)) return "—";
  return formatINR(Math.trunc(paise), opts);
}
