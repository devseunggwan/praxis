import { roundCents } from "./money";

export function taxFor(subtotal: number, rate: number): number {
  return roundCents(subtotal * rate);
}
