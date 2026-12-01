import assert from "node:assert/strict";
import { calcRentVsRevenue, outputFromTotalTokPerSec } from "../src/lib/idleCompute.ts";

function approx(actual: number | null, expected: number, tol: number, label: string) {
  assert.ok(actual != null, `${label}: expected ${expected}, got null`);
  assert.ok(
    Math.abs(actual - expected) <= tol,
    `${label}: expected ${expected} +/- ${tol}, got ${actual}`,
  );
}

// 1. Sanity check: DeepSeek R1 ($2.18/1M out, $0.50/1M in, 8:1 ratio) at 6,079 output tok/s/GPU
const decodeOnly = calcRentVsRevenue({
  rentPerGpuHour: 15.01,
  outputTokPerSec: 6079,
  promptPerMtok: 0.5,
  completionPerMtok: 2.18,
  inputOutputRatio: 8,
  utilizationPct: 100,
});
approx(decodeOnly.outputTokPerSec, 6079, 0.01, "decode-only output tok/s");
approx(decodeOnly.inputTokPerSec, 48632, 0.01, "decode-only input tok/s");
approx(decodeOnly.outputRevenueAt100Pct, 47.708, 0.02, "decode-only output rev at 100%");
approx(decodeOnly.inputRevenueAt100Pct, 87.538, 0.02, "decode-only input rev at 100%");
approx(decodeOnly.revenueAt100Pct, 135.246, 0.02, "decode-only combined rev at 100%");
approx(decodeOnly.breakevenUtilPct, 11.1, 0.05, "decode-only break-even %");
approx(decodeOnly.outputOnlyBreakevenUtilPct, 31.46, 0.05, "output-only break-even %");

// 2. Primary-source InferenceX 50 tok/s/user (6,079 total tok/s/GPU on 8k/1k -> 675.44 output tok/s)
const out50 = outputFromTotalTokPerSec(6079, 8);
const at50 = calcRentVsRevenue({
  rentPerGpuHour: 15.01,
  outputTokPerSec: out50,
  promptPerMtok: 0.5,
  completionPerMtok: 2.18,
  inputOutputRatio: 8,
  utilizationPct: 50,
});
approx(out50, 675.444, 0.01, "50 tok/s output tok/s");
approx(at50.outputRevenueAt100Pct, 5.301, 0.01, "50 tok/s output rev");
approx(at50.inputRevenueAt100Pct, 9.726, 0.01, "50 tok/s input rev");
approx(at50.revenueAt100Pct, 15.027, 0.01, "50 tok/s total rev");
approx(at50.breakevenUtilPct, 99.89, 0.1, "50 tok/s break-even %");

// 3. Primary-source InferenceX Peak (18,321 total tok/s/GPU on 8k/1k -> 2,035.67 output tok/s)
const outPeak = outputFromTotalTokPerSec(18321, 8);
const peak = calcRentVsRevenue({
  rentPerGpuHour: 15.01,
  outputTokPerSec: outPeak,
  promptPerMtok: 0.5,
  completionPerMtok: 2.18,
  inputOutputRatio: 8,
  utilizationPct: 50,
});
approx(peak.outputRevenueAt100Pct, 15.976, 0.01, "peak output rev");
approx(peak.inputRevenueAt100Pct, 29.314, 0.01, "peak input rev");
approx(peak.revenueAt100Pct, 45.29, 0.01, "peak total rev");
approx(peak.breakevenUtilPct, 33.14, 0.1, "peak break-even %");
approx(peak.revenueAtUtil, 22.645, 0.01, "peak rev at 50%");
approx(peak.netMarginPerHour, 7.635, 0.01, "peak net margin at 50%");

// 4. Zero throughput edge case
const zero = calcRentVsRevenue({
  rentPerGpuHour: 15.01,
  outputTokPerSec: 0,
  promptPerMtok: 0.5,
  completionPerMtok: 2.18,
  inputOutputRatio: 8,
  utilizationPct: 50,
});
assert.equal(zero.breakevenUtilPct, null);
assert.equal(zero.outputOnlyBreakevenUtilPct, null);
approx(zero.netMarginPerHour, -15.01, 0.001, "zero throughput margin");

console.log("idle calculator check ok (4 scenarios verified)");
