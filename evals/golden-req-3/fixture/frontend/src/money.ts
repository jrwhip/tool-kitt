/** Formatting helpers shared by every view that shows a price. */

const USD = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

/** Format a whole number of cents as US dollars, e.g. 123456 -> "$1,234.56". */
export function formatCents(cents: number): string {
  return USD.format(cents / 100);
}
