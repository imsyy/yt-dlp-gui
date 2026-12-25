import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { createRenderer, nextTick } from "vue";
import { invoke } from "@tauri-apps/api/core";
import { useChannelArchive } from "@/composables/useChannelArchive";
import { showErrorDialog } from "@/utils/format";
import type { ChannelVideoRecord, ChannelVideosPage, ChannelVideosQuery } from "@/types";

vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn() }));
vi.mock("@tauri-apps/api/event", () => ({ listen: vi.fn(async () => () => {}) }));
vi.mock("@tauri-apps/plugin-dialog", () => ({ save: vi.fn() }));
vi.mock("vue-i18n", () => ({ useI18n: () => ({ t: (key: string) => key }) }));
vi.mock("@/stores/setting", () => ({ useSettingStore: () => ({}) }));
vi.mock("@/stores/video", () => ({ useVideoStore: () => ({}) }));
vi.mock("@/utils/format", () => ({
  showErrorDialog: vi.fn(),
  formatError: (error: string) => error,
  sanitizeFilename: (name: string) => name,
}));

const renderer = createRenderer<Record<string, never>, Record<string, never>>({
  createElement: () => ({}),
  createText: () => ({}),
  createComment: () => ({}),
  setText: () => {},
  setElementText: () => {},
  patchProp: () => {},
  parentNode: () => null,
  nextSibling: () => null,
  insert: () => {},
  remove: () => {},
});

interface Request {
  query: ChannelVideosQuery;
  resolve: (page: ChannelVideosPage) => void;
  reject: (error: Error) => void;
}

let requests: Request[];
let unmount: (() => void) | undefined;

const video = (id: string, channelId = "channel-a"): ChannelVideoRecord => ({
  id,
  channelId,
  videoId: id,
  url: `https://example.com/${id}`,
  title: id,
  thumbnail: "",
  duration: null,
  viewCount: null,
  publishedAt: null,
  publishedAccuracy: "approx",
  contentType: "video",
  createdAt: 0,
});

const settle = async () => {
  for (let i = 0; i < 12; i++) await Promise.resolve();
  await nextTick();
};

const respond = async (index: number, items: ChannelVideoRecord[], total = items.length) => {
  const request = requests[index];
  request.resolve({
    items,
    total,
    page: request.query.page,
    pageSize: request.query.pageSize,
  });
  await settle();
};

const mountArchive = async () => {
  let archive!: ReturnType<typeof useChannelArchive>;
  const app = renderer.createApp({
    setup() {
      archive = useChannelArchive();
      return () => null;
    },
  });
  app.mount({});
  unmount = () => app.unmount();
  await settle();
  return archive;
};

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  requests = [];
  vi.mocked(invoke).mockImplementation((command, args) => {
    if (command === "channel_get_videos") {
      return new Promise((resolve, reject) => {
        requests.push({
          query: (args as { query: ChannelVideosQuery }).query,
          resolve,
          reject,
        });
      });
    }
    return Promise.resolve([]) as ReturnType<typeof invoke>;
  });
});

afterEach(() => {
  unmount?.();
  unmount = undefined;
  vi.useRealTimers();
});

test("an outdated search cannot replace a newer same-channel query or fetch more pages", async () => {
  const archive = await mountArchive();
  archive.searchQuery.value = "old";
  await vi.advanceTimersByTimeAsync(300);
  archive.selectChannel("channel-a");
  await nextTick();

  archive.searchQuery.value = "new";
  await vi.advanceTimersByTimeAsync(300);
  expect(requests.map(({ query }) => query.query)).toEqual(["old", "new"]);
  await respond(1, [video("new")]);

  await respond(0, [video("old")], 1001);
  expect(requests).toHaveLength(2);
  expect(archive.videos.value.map(({ id }) => id)).toEqual(["new"]);
  expect(archive.total.value).toBe(1);
  expect(archive.videosLoading.value).toBe(false);
});

test("stale errors cannot clear the current filter's loading state or show a dialog", async () => {
  const archive = await mountArchive();
  archive.selectChannel("channel-a");
  await nextTick();
  archive.contentType.value = "short";
  archive.sortBy.value = "view_count";
  archive.sortOrder.value = "asc";
  await nextTick();

  expect(requests[1].query).toMatchObject({
    contentType: "short",
    sortBy: "view_count",
    sortOrder: "asc",
  });
  requests[0].reject(new Error("old"));
  await settle();
  expect(archive.videosLoading.value).toBe(true);
  expect(showErrorDialog).not.toHaveBeenCalled();

  requests[1].reject(new Error("current"));
  await settle();
  expect(archive.videosLoading.value).toBe(false);
  expect(showErrorDialog).toHaveBeenCalledExactlyOnceWith("Error: current");
});

test("clearing and reselecting a channel invalidates all previous loads", async () => {
  const archive = await mountArchive();
  archive.selectChannel("channel-a");
  await nextTick();
  archive.selectChannel("channel-b");
  await nextTick();
  archive.activeChannelId.value = null;
  await nextTick();
  expect(archive.videosLoading.value).toBe(false);
  expect(archive.videos.value).toEqual([]);
  expect(archive.total.value).toBe(0);

  archive.selectChannel("channel-a");
  await nextTick();
  await respond(2, [video("current")]);
  await respond(1, [video("previous-b", "channel-b")], 1001);
  await respond(0, [video("previous-a")]);
  expect(requests).toHaveLength(3);
  expect(archive.videos.value.map(({ id }) => id)).toEqual(["current"]);
  expect(archive.total.value).toBe(1);
});

test("a current multi-page query publishes the complete list and total together", async () => {
  const archive = await mountArchive();
  archive.selectChannel("channel-a");
  await nextTick();
  const firstPage = Array.from({ length: 1000 }, (_, index) => video(String(index)));
  await respond(0, firstPage, 1001);
  expect(requests[1].query).toEqual({ ...requests[0].query, page: 2 });
  expect(archive.videos.value).toEqual([]);
  expect(archive.total.value).toBe(0);
  expect(archive.videosLoading.value).toBe(true);

  await respond(1, [video("last")], 1001);
  expect(archive.videos.value).toHaveLength(1001);
  expect(archive.videos.value[1000].id).toBe("last");
  expect(archive.total.value).toBe(1001);
  expect(archive.videosLoading.value).toBe(false);
});

test("unmounting the archive stops an in-flight load", async () => {
  const archive = await mountArchive();
  archive.selectChannel("channel-a");
  await nextTick();
  unmount?.();
  unmount = undefined;
  await respond(0, [video("old")], 1001);
  expect(requests).toHaveLength(1);
  expect(archive.videos.value).toEqual([]);
  expect(archive.total.value).toBe(0);
});
