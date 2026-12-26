import { roundCents } from "./money";

export function orderTotal(prices: number[]): number {
  const sum = prices.reduce((acc, price) => acc + price, 0);
  return roundCents(sum);
}
