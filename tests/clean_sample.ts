// Clean sample: standards stay intact.
export function sum(items: number[]): number {
  return items.reduce((total, item) => total + item, 0);
}

test("sums checkout items", () => {
  expect(sum([2, 3])).toBe(5);
});
