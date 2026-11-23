// Run with: node --test src/money.test.ts  (Node >= 23 strips TypeScript types natively)
import { test } from "node:test";
import assert from "node:assert/strict";
import { diffPaise, formatINR, formatINRShort, groupIndian, parseINR, signedPaise, sumPaise } from "./money.ts";

test("groupIndian uses lakh/crore grouping", () => {
  assert.equal(groupIndian("0"), "0");
  assert.equal(groupIndian("123"), "123");
  assert.equal(groupIndian("1234"), "1,234");
  assert.equal(groupIndian("123456"), "1,23,456");
  assert.equal(groupIndian("12345678"), "1,23,45,678");
});

test("formatINR formats integer paise", () => {
  assert.equal(formatINR(12345678), "₹1,23,456.78");
  assert.equal(formatINR(5), "₹0.05");
  assert.equal(formatINR(0), "₹0.00");
  assert.equal(formatINR(-100000), "-₹1,000.00");
  assert.equal(formatINR(-100000, { negative: "paren" }), "(₹1,000.00)");
  assert.equal(formatINR(100, { plusSign: true }), "+₹1.00");
  assert.equal(formatINR(null), "—");
  assert.equal(formatINR("999999999999999999"), "₹9,99,99,99,99,99,99,999.99");
  assert.throws(() => formatINR(12.5));
});

test("formatINRShort", () => {
  assert.equal(formatINRShort(12345678), "₹1.23 L");
  assert.equal(formatINRShort(4_56_00_000_00), "₹4.56 Cr");
  assert.equal(formatINRShort(99900), "₹999");
});

test("parseINR parses Indian formatted input to paise", () => {
  assert.equal(parseINR("1,23,456.78"), 12345678);
  assert.equal(parseINR("₹ 1,23,456.78"), 12345678);
  assert.equal(parseINR("Rs. 500"), 50000);
  assert.equal(parseINR("10.5"), 1050);
  assert.equal(parseINR("(1,000.00)"), -100000);
  assert.equal(parseINR("-250"), -25000);
  assert.equal(parseINR(""), null);
  assert.throws(() => parseINR("12.345"));
  assert.throws(() => parseINR("abc"));
});

test("sum and diff are exact", () => {
  assert.equal(sumPaise([10, 20, null, "30"]), 60);
  assert.equal(sumPaise([1, 2]), 3); // 0.01 + 0.02 in rupees, no float drift
  assert.equal(diffPaise(30, 10), 20);
  assert.equal(signedPaise(500, "dr"), -500);
});
