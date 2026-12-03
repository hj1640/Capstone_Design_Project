export function formatBananaQuantity(quantity: number): string {
  if (Number.isInteger(quantity)) return `${quantity}개`;
  const whole = Math.floor(quantity);
  const hundredths = Math.round((quantity - whole) * 100);
  const fraction = ({ 25: '1/4개', 50: '1/2개', 75: '3/4개' } as Record<number, string>)[hundredths];
  if (fraction) return `${whole ? `${whole}개 + ` : ''}${fraction}`;
  // Keep small nonzero values distinguishable from a finished item.
  if (quantity < 0.01) return '0.01개 미만';
  return `약 ${Math.round(quantity * 100) / 100}개`;
}

export function formatMeasuredBananas(parts: number[]): string {
  const remaining = parts.filter(part => part > 0);
  if (!remaining.length) return '0개';
  if (remaining.every(part => part === 1)) return `${remaining.length}개`;
  return remaining.sort((a, b) => b - a).map(formatBananaQuantity).join(' + ');
}
