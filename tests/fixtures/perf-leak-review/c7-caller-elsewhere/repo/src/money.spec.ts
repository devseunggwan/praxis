import { roundCents } from "./money";

test("rounds to whole cents", () => {
  expect(roundCents(3.14159)).toBe(3.14);
});
