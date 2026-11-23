export const ENGAGEMENT_TYPES: [string, string][] = [
  ["income_tax", "Income tax (ITR preparation)"],
  ["gst", "GST (returns & 2B matching)"],
  ["tds", "TDS"],
  ["audit", "Tax audit / statutory audit support"],
];
export const CLIENT_TYPES: [string, string][] = [
  ["individual", "Individual"], ["huf", "HUF"], ["firm", "Partnership firm"], ["llp", "LLP"], ["company", "Company"], ["trust", "Trust / AOP"],
];

/** Financial years around today, newest first: e.g. ["2026-27", "2025-26", ...]. */
export function fyOptions(count = 6): string[] {
  const now = new Date();
  const start = now.getMonth() >= 3 ? now.getFullYear() : now.getFullYear() - 1; // FY starts 1 April
  return Array.from({ length: count }, (_, i) => {
    const y = start - i;
    return `${y}-${String((y + 1) % 100).padStart(2, "0")}`;
  });
}

export const DOC_TYPE_LABEL: Record<string, string> = {
  bank_statement: "Bank statement", ledger: "Ledger", form16: "Form 16", ais: "AIS", tis: "TIS", form26as: "Form 26AS / 168",
  gstr2b: "GSTR-2B", purchase_register: "Purchase register", sales_register: "Sales register", invoice: "Invoice",
  salary_slip: "Salary slip", capital_gains: "Capital gains", rent_receipt: "Rent receipt", investment_proof: "Investment proof", other: "Other",
};
