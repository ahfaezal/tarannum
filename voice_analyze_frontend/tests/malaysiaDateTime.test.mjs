import test from "node:test";
import assert from "node:assert/strict";
import { formatMalaysiaDateTime, malaysiaYearMonth, parseUtcTimestamp } from "../utils/malaysiaDateTime.ts";

test("naive UTC recording timestamps display in Malaysia eight hours later", () => {
  const options = { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false };
  assert.equal(formatMalaysiaDateTime("2026-12-24T14:21:10.260965", options), formatMalaysiaDateTime("2026-12-24T22:21:10+08:00", options));
  assert.equal(parseUtcTimestamp("2026-12-24T14:21:10.260965").toISOString(), "2026-12-24T14:21:10.260Z");
});

test("explicit UTC and offsets describe the same instant without double conversion", () => {
  assert.equal(parseUtcTimestamp("2026-12-24T14:21:10Z").getTime(), parseUtcTimestamp("2026-12-24T22:21:10+08:00").getTime());
  assert.equal(formatMalaysiaDateTime("2026-12-24T14:21:10Z", { hour: "2-digit", minute: "2-digit", hour12: false }), "22:21");
});

test("month boundary follows Malaysia time and invalid input is safe", () => {
  assert.equal(malaysiaYearMonth("2026-12-31T16:30:00"), "2027-01");
  assert.equal(malaysiaYearMonth("2026-12-31T15:30:00Z"), "2026-12");
  assert.equal(formatMalaysiaDateTime("invalid"), "—");
});
