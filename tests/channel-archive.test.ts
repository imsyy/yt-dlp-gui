import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { createRenderer, nextTick, reactive } from "vue";
import { invoke } from "@tauri-apps/api/core";
import { listen, type Event } from "@tauri-apps/api/event";
import { save } from "@tauri-apps/plugin-dialog";
import { useChannelArchive } from "@/composables/useChannelArchive";
import { showErrorDialog } from "@/utils/format";
import type {
  ChannelRecord,
  ChannelSyncProgressPayload,
  ChannelVideoRecord,
  ChannelVideosPage,
  ChannelVideosQuery,
} from "@/types";

vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn() }));
vi.mock("@tauri-apps/api/event", () => ({ listen: vi.fn(async () => () => {}) }));
vi.mock("@tauri-apps/plugin-dialog", () => ({ save: vi.fn() }));
vi.mock("vue-i18n", () => ({ useI18n: () => ({ t: (key: string) => key }) }));
vi.mock("@/stores/setting", () => ({ useSettingStore: () => settings }));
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

interface MarkerRequest {
  args: { channelId: string; recordIds: string[]; downloaded: boolean };
  resolve: () => void;
  reject: (error: Error) => void;
}

const settings = reactive<{ channelArchiveOrder: string[] | null }>({ channelArchiveOrder: null });
let channelRows: ChannelRecord[];
let syncProgress: ((event: Event<ChannelSyncProgressPayload>) => void) | undefined;
let requests: Request[];
let marks: MarkerRequest[];
let unmount: (() => void) | undefined;

const channel = (id: string): ChannelRecord => ({
  id,
  title: "Same title",
  url: `https://example.com/${id}`,
  uploader: "",
  uploaderId: "",
  avatar: "",
  banner: "",
  description: "",
  platform: "youtube",
  subscriberCount: null,
  videoCount: 0,
  lastSyncedAt: null,
  syncStatus: "idle",
  syncError: null,
  createdAt: 0,
});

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
  manuallyDownloaded: false,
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
  marks = [];
  channelRows = [];
  settings.channelArchiveOrder = null;
  syncProgress = undefined;
  vi.mocked(listen).mockImplementation(async (event, handler) => {
    if (event === "channel-sync-progress") {
      syncProgress = handler as (event: Event<ChannelSyncProgressPayload>) => void;
    }
    return () => {};
  });
  vi.mocked(invoke).mockImplementation((command, args) => {
    if (command === "channel_list") {
      return Promise.resolve(channelRows) as ReturnType<typeof invoke>;
    }
    if (command === "channel_get_videos") {
      return new Promise((resolve, reject) => {
        requests.push({
          query: (args as { query: ChannelVideosQuery }).query,
          resolve,
          reject,
        });
      });
    }
    if (command === "channel_set_videos_downloaded") {
      return new Promise<void>((resolve, reject) => {
        marks.push({ args: args as MarkerRequest["args"], resolve, reject });
      }) as ReturnType<typeof invoke>;
    }
    return Promise.resolve([]) as ReturnType<typeof invoke>;
  });
});

afterEach(() => {
  unmount?.();
  unmount = undefined;
  vi.useRealTimers();
  vi.unstubAllGlobals();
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

test("manual download marks update selected rows only after IPC succeeds and can be undone", async () => {
  const archive = await mountArchive();
  archive.selectChannel("channel-a");
  await nextTick();
  await respond(0, [video("one"), video("two")]);
  const selected = [archive.videos.value[0]];
  const mark = archive.markVideosDownloaded(selected, true);
  expect(marks[0].args).toEqual({
    channelId: "channel-a",
    recordIds: ["one"],
    downloaded: true,
  });
  expect(archive.markingVideos.value).toBe(true);
  expect(selected[0].manuallyDownloaded).toBe(false);
  await archive.markVideosDownloaded(selected, false);
  expect(marks).toHaveLength(1);
  marks[0].resolve();
  await mark;
  expect(archive.videos.value.map((v) => v.manuallyDownloaded)).toEqual([true, false]);
  // Large archives need not reload the entire list for a normal mark.
  expect(requests).toHaveLength(1);
  const failed = archive.markVideosDownloaded(selected, false);
  marks[1].reject(new Error("write failed"));
  await failed;
  expect(selected[0].manuallyDownloaded).toBe(true);
  expect(showErrorDialog).toHaveBeenCalledExactlyOnceWith("Error: write failed");
  const unmark = archive.markVideosDownloaded(selected, false);
  marks[2].resolve();
  await unmark;
  expect(selected[0].manuallyDownloaded).toBe(false);
  expect(archive.markingVideos.value).toBe(false);
});

test("a pending same-channel query cannot restore stale marks after a write", async () => {
  const archive = await mountArchive();
  archive.selectChannel("channel-a");
  await nextTick();
  await respond(0, [video("one")]);
  const selected = archive.videos.value.slice();
  const mark = archive.markVideosDownloaded(selected, true);
  archive.contentType.value = "short";
  await nextTick();
  expect(requests[1].query.contentType).toBe("short");
  expect(archive.videosLoading.value).toBe(true);

  marks[0].resolve();
  await settle();
  expect(requests[2].query).toEqual(requests[1].query);
  await respond(2, [{ ...video("one"), contentType: "short", manuallyDownloaded: true }]);
  await mark;
  await respond(1, [{ ...video("one"), contentType: "short" }]);
  expect(archive.videos.value[0].manuallyDownloaded).toBe(true);
  expect(archive.markingVideos.value).toBe(false);
});

test("changing channels while marking does not mark rows of the newly selected channel", async () => {
  const archive = await mountArchive();
  archive.selectChannel("channel-a");
  await nextTick();
  await archive.markVideosDownloaded([video("one")], true);
  expect(marks).toHaveLength(0);
  await respond(0, [video("one")]);
  const selected = archive.videos.value.slice();
  const mark = archive.markVideosDownloaded(selected, true);
  archive.selectChannel("channel-b");
  await nextTick();
  await respond(1, [video("one", "channel-b")]);
  marks[0].resolve();
  await mark;
  expect(archive.videos.value[0].channelId).toBe("channel-b");
  expect(archive.videos.value[0].manuallyDownloaded).toBe(false);
  await archive.markVideosDownloaded(selected, true);
  expect(marks).toHaveLength(1);
});

test("channel ordering is opt-in, preserves selection, and reconciles new and deleted IDs", async () => {
  channelRows = ["b", "a", "c"].map(channel);
  let archive = await mountArchive();
  const ids = () => archive.channels.value.map(({ id }) => id);
  expect(ids()).toEqual(["b", "a", "c"]);
  expect(settings.channelArchiveOrder).toBeNull();
  archive.moveChannel("b", "a", true);
  archive.moveChannel("c", "missing", false);
  expect(settings.channelArchiveOrder).toBeNull();

  archive.selectChannel("a");
  archive.moveChannel("c", "b", true);
  expect(ids()).toEqual(["c", "b", "a"]);
  expect(archive.activeChannelId.value).toBe("a");
  expect(settings.channelArchiveOrder).toEqual(ids());

  unmount?.();
  channelRows = ["d", "a", "c"].map(channel);
  archive = await mountArchive();
  expect(ids()).toEqual(["c", "a", "d"]);
  expect(settings.channelArchiveOrder).toEqual(ids());

  archive.selectChannel("a");
  archive.resetChannelOrder();
  expect(ids()).toEqual(["d", "a", "c"]);
  expect(archive.activeChannelId.value).toBe("a");
  expect(settings.channelArchiveOrder).toBeNull();

  unmount?.();
  channelRows = ["a", "c", "d"].map(channel);
  archive = await mountArchive();
  expect(ids()).toEqual(["a", "c", "d"]);
  expect(settings.channelArchiveOrder).toBeNull();
});

test("an outdated channel refresh cannot prune saved order or change the active channel", async () => {
  channelRows = ["a", "b", "c"].map(channel);
  const archive = await mountArchive();
  archive.moveChannel("c", "a", true);
  archive.selectChannel("b");
  await nextTick();
  vi.stubGlobal("window", { $message: { success: vi.fn() } });
  const pending: Array<(list: ChannelRecord[]) => void> = [];
  vi.mocked(invoke).mockImplementation((command) => {
    if (command === "channel_list") {
      return new Promise((resolve) => pending.push(resolve));
    }
    return Promise.resolve([]) as ReturnType<typeof invoke>;
  });
  const completed = (channelId: string) =>
    syncProgress?.({
      event: "channel-sync-progress",
      id: 0,
      payload: { channelId, status: "completed", newSynced: 1, totalSynced: 1 },
    });

  await nextTick();
  completed("a");
  completed("c");
  expect(pending).toHaveLength(2);
  pending[1](["d", "c", "b", "a"].map(channel));
  await settle();
  pending[0](["a", "c"].map(channel));
  await settle();

  expect(archive.channels.value.map(({ id }) => id)).toEqual(["c", "a", "b", "d"]);
  expect(settings.channelArchiveOrder).toEqual(["c", "a", "b", "d"]);
  expect(archive.activeChannelId.value).toBe("b");
});

test("export refuses stale rows while a new channel or filter is loading or failed", async () => {
  channelRows = [channel("channel-a"), channel("channel-b")];
  const archive = await mountArchive();
  await respond(0, [video("a")]);
  vi.mocked(save).mockResolvedValue(null);

  archive.selectChannel("channel-b");
  await archive.exportVideos("json");
  expect(save).not.toHaveBeenCalled();
  await nextTick();
  await archive.exportVideos("json");
  expect(save).not.toHaveBeenCalled();
  requests[1].reject(new Error("query failed"));
  await settle();
  await archive.exportVideos("json");
  expect(save).not.toHaveBeenCalled();

  const reload = archive.loadVideos();
  await respond(2, [video("b", "channel-b")]);
  await reload;
  await archive.exportVideos("json");
  expect(save).toHaveBeenCalledTimes(1);
  expect(invoke).not.toHaveBeenCalledWith("tool_save_text_to_file", expect.anything());

  archive.searchQuery.value = "new filter";
  await archive.exportVideos("json");
  expect(save).toHaveBeenCalledTimes(1);
});

test.each(["json", "csv"] as const)(
  "export captures matching channel rows before the %s save dialog",
  async (format) => {
    channelRows = [
      { ...channel("channel-a"), title: "Channel A" },
      { ...channel("channel-b"), title: "Channel B" },
    ];
    const archive = await mountArchive();
    await respond(0, [video("only-a")]);
    vi.stubGlobal("window", { $message: { success: vi.fn() } });
    let finishSave!: (path: string) => void;
    vi.mocked(save).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishSave = resolve;
        }),
    );
    const exportTask = archive.exportVideos(format);
    expect(save).toHaveBeenCalledWith(
      expect.objectContaining({ defaultPath: `Channel A_videos.${format}` }),
    );
    archive.selectChannel("channel-b");
    await nextTick();
    await respond(1, [video("only-b", "channel-b")]);
    finishSave(`/synthetic/A.${format}`);
    await exportTask;
    expect(invoke).toHaveBeenCalledWith("tool_save_text_to_file", {
      filePath: `/synthetic/A.${format}`,
      content: expect.stringContaining("only-a"),
    });
    expect(invoke).not.toHaveBeenCalledWith(
      "tool_save_text_to_file",
      expect.objectContaining({
        content: expect.stringContaining("only-b"),
      }),
    );
  },
);
