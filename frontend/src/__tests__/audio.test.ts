import { describe, expect, it } from "vitest";
import { downsampleTo16kPCM } from "../audio";

describe("downsampleTo16kPCM", () => {
  it("halves 32kHz input to 16kHz PCM16 and clamps", () => {
    const n = 3200; // 0.1s at 32k
    const input = new Float32Array(n).fill(0.5);
    const out = downsampleTo16kPCM(input, 32000);
    expect(out.byteLength).toBe(Math.floor(n / 2) * 2);
    const dv = new DataView(out);
    expect(dv.getInt16(0, true)).toBeGreaterThan(16000); // 0.5 * 32767
  });

  it("clamps out-of-range samples", () => {
    const out = downsampleTo16kPCM(new Float32Array([2, -2]), 16000);
    const dv = new DataView(out);
    expect(dv.getInt16(0, true)).toBe(32767);
  });
});
