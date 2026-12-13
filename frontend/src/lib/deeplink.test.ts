import { describe, expect, it } from "vitest";
import { DEEP_LINK_EPSILON_S, deepLinkValue, parseDeepLinkTime, segmentIndexAt } from "@/lib/deeplink";
import { clock, searchQueryString } from "@/lib/search";

describe("deep links", () => {
  it("parses seconds and clock formats", () => {
    expect(parseDeepLinkTime("754")).toBe(754);
    expect(parseDeepLinkTime("12.5")).toBe(12.5);
    expect(parseDeepLinkTime("12:34")).toBe(754);
    expect(parseDeepLinkTime("1:02:03")).toBe(3723);
    expect(parseDeepLinkTime("abc")).toBeNull();
    expect(parseDeepLinkTime(null)).toBeNull();
  });

  it("finds the segment containing a time", () => {
    const starts = [0, 4.5, 9.5, 65];
    expect(segmentIndexAt(starts, 0)).toBe(0);
    expect(segmentIndexAt(starts, 5)).toBe(1);
    expect(segmentIndexAt(starts, 64.9)).toBe(2);
    expect(segmentIndexAt(starts, 999)).toBe(3);
    expect(segmentIndexAt([], 3)).toBe(0);
  });

  it("links from search land on the matched segment, not the one before", () => {
    // Search results link to start_s rounded to 0.01 s; a whole-second floor would pick line 1.
    const starts = [0, 10.2, 12.705, 20];
    for (const idx of [1, 2, 3]) {
      const t = parseDeepLinkTime(deepLinkValue(starts[idx]))! + DEEP_LINK_EPSILON_S;
      expect(segmentIndexAt(starts, t)).toBe(idx);
    }
    expect(deepLinkValue(12.705)).toMatch(/^12\.7\d?$/);
    expect(deepLinkValue(754)).toBe("754");
    expect(deepLinkValue(-1)).toBe("0");
  });
});

describe("search helpers", () => {
  it("formats clock times", () => {
    expect(clock(65.9)).toBe("01:05");
    expect(clock(3725)).toBe("1:02:05");
  });

  it("builds the query string with local-day bounds", () => {
    const qs = new URLSearchParams(searchQueryString({ q: '"budget" plan', speaker: "Bob", from: "2026-12-01", to: "2026-12-02", offset: 20 }));
    expect(qs.get("q")).toBe('"budget" plan');
    expect(qs.get("speaker")).toBe("Bob");
    expect(new Date(qs.get("from")!).getTime()).toBe(new Date(2026, 11, 1, 0, 0, 0, 0).getTime());
    expect(new Date(qs.get("to")!).getTime()).toBe(new Date(2026, 11, 2, 23, 59, 59, 999).getTime());
    expect(qs.get("offset")).toBe("20");
    expect(qs.get("team_id")).toBeNull();
  });
});
