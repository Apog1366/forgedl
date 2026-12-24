import { describe, it, expect } from "vitest";
import { formatSpeed } from "./formatSpeed";

describe("formatSpeed", () => {
  it("formats zero speed in MB/s", () => {
    expect(formatSpeed(0)).toBe("0.00 MB/s");
  });

  it("formats small speeds without B/s", () => {
    expect(formatSpeed(512)).toBe("0.00 MB/s");
  });

  it("formats 1 MiB/s", () => {
    expect(formatSpeed(1024 * 1024)).toBe("1.00 MB/s");
  });

  it("formats multiple MiB/s", () => {
    expect(formatSpeed(5 * 1024 * 1024)).toBe("5.00 MB/s");
  });

  it("returns em dash for unknown speed", () => {
    expect(formatSpeed(undefined)).toBe("—");
  });
});
