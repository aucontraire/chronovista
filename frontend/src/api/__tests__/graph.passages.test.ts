/**
 * Tests for the Feature 118 passages fetchers and the Feature 123 proximity fetchers: exact URL and
 * query string.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { apiFetch } from "../config";
import {
  DEFAULT_PROXIMITY_REQUEST,
  fetchFartherVideos,
  fetchNeighborhood,
  fetchPairPassages,
  fetchProximityPair,
  fetchProximityPartners,
} from "../graph";

vi.mock("../config", async () => {
  const actual = await vi.importActual<typeof import("../config")>("../config");
  return { ...actual, apiFetch: vi.fn() };
});

const mockedApiFetch = vi.mocked(apiFetch);

beforeEach(() => {
  vi.clearAllMocks();
  mockedApiFetch.mockResolvedValue({});
});

describe("fetchPairPassages", () => {
  it("sends a, b and window only when no paging is given", async () => {
    await fetchPairPassages({ a: "id-a", b: "id-b", window: 30 });
    expect(mockedApiFetch.mock.calls[0]?.[0]).toBe(
      "/graph/connect/passages?a=id-a&b=id-b&window=30",
    );
  });

  it("appends limit and offset when given", async () => {
    await fetchPairPassages({ a: "id-a", b: "id-b", window: 120, limit: 12, offset: 24 });
    expect(mockedApiFetch.mock.calls[0]?.[0]).toBe(
      "/graph/connect/passages?a=id-a&b=id-b&window=120&limit=12&offset=24",
    );
  });

  it("keeps offset 0 (falsy but present)", async () => {
    await fetchPairPassages({ a: "id-a", b: "id-b", window: 15, offset: 0 });
    expect(mockedApiFetch.mock.calls[0]?.[0]).toContain("&offset=0");
  });
});

describe("fetchFartherVideos", () => {
  it("targets the farther endpoint without paging", async () => {
    await fetchFartherVideos({ a: "id-a", b: "id-b", window: 60 });
    expect(mockedApiFetch.mock.calls[0]?.[0]).toBe(
      "/graph/connect/passages/farther?a=id-a&b=id-b&window=60",
    );
  });

  it("appends limit and offset when given", async () => {
    await fetchFartherVideos({ a: "id-a", b: "id-b", window: 60, limit: 20, offset: 40 });
    expect(mockedApiFetch.mock.calls[0]?.[0]).toBe(
      "/graph/connect/passages/farther?a=id-a&b=id-b&window=60&limit=20&offset=40",
    );
  });
});

describe("fetchProximityPartners", () => {
  it("sends the entity and every setting, with the default paging left to the server", async () => {
    await fetchProximityPartners({ entity: "e1", settings: DEFAULT_PROXIMITY_REQUEST });
    expect(mockedApiFetch.mock.calls[0]?.[0]).toBe(
      "/graph/proximity/partners?entity=e1&window=30&min_videos=1",
    );
  });

  it("sends the range, filters and paging when given, keeping offset 0", async () => {
    await fetchProximityPartners({
      entity: "e1",
      settings: { window: 120, minVideos: 2, maxVideos: 5, excludeRelated: true, hideReviewed: true },
      limit: 25,
      offset: 0,
    });
    expect(mockedApiFetch.mock.calls[0]?.[0]).toBe(
      "/graph/proximity/partners?entity=e1&window=120&min_videos=2&max_videos=5&exclude_related=true&hide_reviewed=true&limit=25&offset=0",
    );
  });
});

describe("fetchProximityPair", () => {
  it("sends both entities and every setting, with a 30 s timeout", async () => {
    await fetchProximityPair({
      a: "e1",
      b: "e2",
      settings: { window: 60, minVideos: 2, maxVideos: 5, excludeRelated: true, hideReviewed: true },
    });
    expect(mockedApiFetch.mock.calls[0]?.[0]).toBe(
      "/graph/proximity/pair?a=e1&b=e2&window=60&min_videos=2&max_videos=5&exclude_related=true&hide_reviewed=true",
    );
    expect(mockedApiFetch.mock.calls[0]?.[1]).toMatchObject({ timeout: 30000 });
  });

  it("leaves the range's top and the filters out when they are not set", async () => {
    await fetchProximityPair({ a: "e1", b: "e2", settings: DEFAULT_PROXIMITY_REQUEST });
    expect(mockedApiFetch.mock.calls[0]?.[0]).toBe("/graph/proximity/pair?a=e1&b=e2&window=30&min_videos=1");
  });
});

describe("fetchNeighborhood proximity_limit", () => {
  it("is sent only with the proximity layer", async () => {
    await fetchNeighborhood({ seeds: ["s"], edgeTypes: ["verified", "proximity"], proximityLimit: 30 });
    expect(mockedApiFetch.mock.calls[0]?.[0]).toContain("&proximity_limit=30");
    await fetchNeighborhood({ seeds: ["s"], edgeTypes: ["verified"], proximityLimit: 30 });
    expect(mockedApiFetch.mock.calls[1]?.[0]).not.toContain("proximity_limit");
  });
});

describe("fetchNeighborhood shared (Feature 127)", () => {
  it("sends shared=true and the proximity settings even when the transcript layer is not requested", async () => {
    await fetchNeighborhood({
      seeds: ["a", "b"],
      edgeTypes: ["verified"],
      shared: true,
      proximity: { ...DEFAULT_PROXIMITY_REQUEST, window: 60, minVideos: 2 },
    });
    const url = String(mockedApiFetch.mock.calls[0]?.[0]);
    expect(url).toContain("shared=true");
    expect(url).toContain("window=60");
    expect(url).toContain("min_videos=2");
    expect(url).not.toContain("edge_types=proximity");
  });

  it("sends neither shared nor proximity settings for a plain request", async () => {
    await fetchNeighborhood({ seeds: ["a"], edgeTypes: ["verified"] });
    const url = String(mockedApiFetch.mock.calls[0]?.[0]);
    expect(url).not.toContain("shared");
    expect(url).not.toContain("window=");
  });
});

describe("fetchSharedPartners", () => {
  it("repeats seed and edge_types, and sends the settings and paging", async () => {
    const { fetchSharedPartners } = await import("../graph");
    await fetchSharedPartners({
      seeds: ["a", "b"],
      edgeTypes: ["verified", "proximity"],
      maxCategorySize: 40,
      settings: DEFAULT_PROXIMITY_REQUEST,
      limit: 25,
      offset: 50,
    });
    const url = String(mockedApiFetch.mock.calls[0]?.[0]);
    expect(url.startsWith("/graph/shared-partners?seed=a&seed=b&edge_types=verified&edge_types=proximity")).toBe(true);
    expect(url).toContain("max_category_size=40");
    expect(url).toContain("limit=25&offset=50");
  });
});
