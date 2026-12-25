import { beforeEach, expect, test, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { invoke } from "@tauri-apps/api/core";
import { useVideoStore } from "@/stores/video";

vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn() }));
vi.mock("@/stores/setting", () => ({
  useSettingStore: () => ({
    cookieMode: "none",
    proxy: "",
    defaultCustomArgs: "--compat-opt no-certifi --sleep-requests 2",
    jsRuntime: "node",
  }),
}));
vi.mock("@/locales", () => ({ default: { global: { t: (key: string) => key } } }));
vi.mock("@/utils/format", () => ({ showErrorDialog: vi.fn() }));

beforeEach(() => {
  setActivePinia(createPinia());
  vi.mocked(invoke).mockReset();
  vi.mocked(invoke).mockResolvedValue({
    info: { title: "Video", formats: [] },
    playlistIncomplete: false,
  });
});

test("does not request Deno installation when an alternate runtime is selected", async () => {
  await useVideoStore().fetchVideoInfo("https://www.youtube.com/watch?v=test");
  expect(invoke).toHaveBeenCalledTimes(1);
  expect(invoke).not.toHaveBeenCalledWith("get_deno_status");
});

test("applies global custom arguments when fetching metadata", async () => {
  const result = await useVideoStore().fetchVideoInfo("https://example.com/video");
  expect(result?.analysisCustomArgs).toBe("--compat-opt no-certifi --sleep-requests 2");
  expect(invoke).toHaveBeenCalledWith(
    "fetch_video_info",
    expect.objectContaining({
      customArgs: "--compat-opt no-certifi --sleep-requests 2",
    }),
  );
});

test.each(["playlist", "multi_video"])("recognizes %s posts with multiple videos", async (type) => {
  vi.mocked(invoke).mockResolvedValue({
    info: {
      _type: type,
      title: "Post",
      entries: [
        { id: "first", title: "First", formats: [], playlist_index: 1 },
        null,
        { id: "third", title: "Third", formats: [], playlist_index: 3 },
      ],
    },
    playlistIncomplete: true,
  });
  const result = await useVideoStore().fetchVideoInfo("https://example.com/post");
  expect(result?.isPlaylist).toBe(true);
  expect(result?.playlistIncomplete).toBe(true);
  expect(result?.playlistEntries.map((entry) => entry.playlist_index)).toEqual([1, 3]);
});

test("uses explicit analysis arguments for metadata refresh, including an empty value", async () => {
  const store = useVideoStore();
  await store.fetchVideoInfo("https://example.com/video", { customArgs: "--sleep-requests 5" });
  expect(invoke).toHaveBeenLastCalledWith(
    "fetch_video_info",
    expect.objectContaining({
      customArgs: "--sleep-requests 5",
    }),
  );
  const result = await store.fetchVideoInfo("https://example.com/video", { customArgs: "" });
  expect(result?.analysisCustomArgs).toBe("");
  expect(invoke).toHaveBeenLastCalledWith(
    "fetch_video_info",
    expect.objectContaining({ customArgs: "" }),
  );
});

test("fast playlist analysis keeps remote entries and original item numbers", async () => {
  vi.mocked(invoke).mockResolvedValue({
    info: {
      _type: "playlist",
      title: "Large playlist",
      requested_entries: [2, 5, 9],
      entries: [
        { _type: "url", id: "first", url: "https://example.com/first" },
        null,
        {
          _type: "url_transparent",
          id: "last",
          url: "https://example.com/last",
        },
      ],
    },
    playlistIncomplete: false,
  });
  const result = await useVideoStore().fetchVideoInfo("https://example.com/collection", {
    fastPlaylist: true,
  });
  expect(invoke).toHaveBeenCalledWith(
    "fetch_video_info",
    expect.objectContaining({
      fastPlaylist: true,
      customArgs: "--compat-opt no-certifi --sleep-requests 2",
    }),
  );
  expect(result?.playlistEntries.map((entry) => entry.playlist_index)).toEqual([2, 9]);
  expect(result?.playlistEntries[0].selectionKey).toBe(
    JSON.stringify(["url", "https://example.com/first", "first"]),
  );
  expect(result?.playlistOverview).toBe(true);
  expect(result?.playlistIncomplete).toBe(false);
  expect(result?.videoFormats).toEqual([]);
});

test("enabling fast playlists does not mark a single video as an overview", async () => {
  const store = useVideoStore();
  const result = await store.fetchVideoInfo("https://example.com/video", { fastPlaylist: true });
  expect(result?.playlistOverview).toBe(false);
  await store.fetchVideoInfo("https://example.com/video");
  expect(invoke).toHaveBeenLastCalledWith(
    "fetch_video_info",
    expect.objectContaining({ fastPlaylist: false }),
  );
});

test("does not use a generated display ID as a playlist selection identity", async () => {
  vi.mocked(invoke).mockResolvedValue({
    info: { _type: "playlist", entries: [{ title: "Unknown" }] },
    playlistIncomplete: false,
  });
  const result = await useVideoStore().fetchVideoInfo("https://example.com/collection");
  expect(result?.playlistEntries[0].id).toBe("1");
  expect(result?.playlistEntries[0].selectionKey).toBeUndefined();
});
