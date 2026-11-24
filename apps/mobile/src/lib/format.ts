/** Date and size formatting (pure, no React Native imports so it can be unit-tested in Node). */
export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return iso;
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return `${Number(m[3])} ${months[Number(m[2]) - 1]} ${m[1]}`;
}

/** Client-side check for items without a server-computed `overdue` flag. */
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
