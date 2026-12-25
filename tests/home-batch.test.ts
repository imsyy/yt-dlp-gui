import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { createRenderer, getCurrentInstance, h, ssrContextKey } from "vue";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { createPinia, disposePinia } from "pinia";
import Home from "@/pages/Home.vue";
import { usePendingStore } from "@/stores/pending";
import type { FetchedVideoData, HomeDownloadBehavior } from "@/types";

const {
  settings,
  fetchVideoInfo,
  readText,
  historyAdd,
  createPreparingTask,
  markPreparationError,
  launchDownload,
  message,
} = vi.hoisted(() => ({
  settings: {
    homeMode: "batch",
    homeDownloadBehavior: "pending" as HomeDownloadBehavior,
    downloadDir: "/downloads",
    showHomeTips: false,
    fastPlaylistAnalysis: false,
    defaultCustomArgs: "",
    quickCustomArgs: "",
    defaultDownloadMode: "default",
    quickDownloadMode: "default",
  },
  fetchVideoInfo: vi.fn(),
  readText: vi.fn(),
  historyAdd: vi.fn(),
  createPreparingTask: vi.fn(),
  markPreparationError: vi.fn(),
  launchDownload: vi.fn(),
  message: { success: vi.fn(), warning: vi.fn(), error: vi.fn() },
}));

vi.mock("@tauri-apps/plugin-clipboard-manager", () => ({ readText }));
vi.mock("@/stores/setting", () => ({ useSettingStore: () => settings }));
vi.mock("@/stores/video", () => ({ useVideoStore: () => ({ fetching: false, fetchVideoInfo }) }));
vi.mock("@/stores/history", () => ({
  useHistoryStore: () => ({ urls: [], items: [], add: historyAdd }),
}));
vi.mock("@/composables/useDownloadLauncher", () => ({
  useDownloadLauncher: () => ({ createPreparingTask, markPreparationError, launchDownload }),
}));
vi.mock("vue-i18n", () => ({
  useI18n: () => ({ t: (key: string, params?: object) => ({ key, params }), tm: () => [] }),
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

interface HomeState {
  batchInput: string;
  batchParsing: boolean;
  handleBatchSearch: () => Promise<void>;
  handlePaste: () => Promise<void>;
}

let unmount: (() => void) | undefined;
const success = "https://example.com/success";
const partial = "https://example.com/partial";
const failed = "https://example.com/failed";
const added = "https://example.com/new";

const media = (url: string, incomplete = false): FetchedVideoData => ({
  url,
  videoInfo: {
    title: url,
    thumbnail: "",
    duration: 60,
    uploader: "",
    view_count: 0,
    upload_date: "",
    description: "",
    formats: [],
    subtitles: {},
    automatic_captions: {},
  },
  videoFormats: [],
  audioFormats: [],
  isPlaylist: incomplete,
  playlistIncomplete: incomplete,
  playlistEntries: incomplete
    ? [{ id: "one", title: "One", duration: 60, url: "https://example.com/one" }]
    : [],
});

const settle = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

const mountHome = async (behavior: HomeDownloadBehavior = "pending") => {
  settings.homeDownloadBehavior = behavior;
  const pinia = createPinia();
  let state!: HomeState;
  const Component = {
    ...Home,
    render: () => {
      state = (getCurrentInstance() as unknown as { setupState: HomeState }).setupState;
      return null;
    },
  };
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", name: "home", component: Component },
      { path: "/pending", name: "pending", component: { render: () => null } },
      { path: "/downloads", name: "downloads", component: { render: () => null } },
    ],
  });
  const app = renderer.createApp({ render: () => h(RouterView) });
  app.use(router);
  app.use(pinia);
  app.provide(ssrContextKey, { modules: new Set() });
  await router.push({ name: "home" });
  await router.isReady();
  app.mount({});
  unmount = () => {
    app.unmount();
    disposePinia(pinia);
  };
  return { state, router, pending: usePendingStore(pinia) };
};

beforeEach(() => {
  vi.resetAllMocks();
  settings.homeMode = "batch";
  vi.stubGlobal("window", { $message: message });
  createPreparingTask.mockImplementation(async (url: string) => url);
  launchDownload.mockResolvedValue("started");
});

afterEach(() => {
  unmount?.();
  unmount = undefined;
  vi.unstubAllGlobals();
});

test("Standard batch keeps only failed URLs and retry does not duplicate successful or partial playlists", async () => {
  const { state, router, pending } = await mountHome();
  state.batchInput = [success, partial, failed, failed].join("\n");
  fetchVideoInfo
    .mockResolvedValueOnce(media(success))
    .mockResolvedValueOnce(media(partial, true))
    .mockResolvedValueOnce(null);
  await state.handleBatchSearch();
  await settle();

  expect(router.currentRoute.value.name).toBe("home");
  expect(state.batchInput).toBe(failed);
  expect(state.batchParsing).toBe(false);
  expect(pending.items.map((item) => item.url)).toEqual([success, partial]);
  expect(pending.items[1].playlistIncomplete).toBe(true);
  expect(message.warning).toHaveBeenCalledWith({
    key: "home.batchWithIncompletePlaylists",
    params: { succeeded: 1, partial: 1, failed: 1 },
  });

  fetchVideoInfo.mockResolvedValueOnce(media(failed));
  await state.handleBatchSearch();
  await settle();
  expect(router.currentRoute.value.name).toBe("pending");
  expect(pending.items.map((item) => item.url)).toEqual([success, partial, failed]);
  expect(fetchVideoInfo.mock.calls.map(([url]) => url)).toEqual([success, partial, failed, failed]);
  expect(createPreparingTask).not.toHaveBeenCalled();
});

test("Standard all-success navigates to Pending and clears the input", async () => {
  const { state, router, pending } = await mountHome();
  state.batchInput = success;
  fetchVideoInfo.mockResolvedValueOnce(media(success));
  await state.handleBatchSearch();
  await settle();
  expect(router.currentRoute.value.name).toBe("pending");
  expect(state.batchInput).toBe("");
  expect(pending.items.map((item) => item.url)).toEqual([success]);
});

test("Standard all-failed keeps the original input and remains on Home", async () => {
  const { state, router, pending } = await mountHome();
  const input = `${failed}\n${failed}`;
  state.batchInput = input;
  fetchVideoInfo.mockResolvedValueOnce(null);
  await state.handleBatchSearch();
  await settle();
  expect(router.currentRoute.value.name).toBe("home");
  expect(state.batchInput).toBe(input);
  expect(pending.items).toHaveLength(0);
  expect(message.error).toHaveBeenCalledWith({ key: "home.batchAllFailed", params: undefined });
});

test("Standard batch preserves new clipboard URLs added during parsing and excludes submitted ones", async () => {
  const { state, router, pending } = await mountHome();
  state.batchInput = [success, failed].join("\n");
  let finish!: (data: FetchedVideoData) => void;
  fetchVideoInfo
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    )
    .mockResolvedValueOnce(null);
  const parsing = state.handleBatchSearch();
  readText.mockResolvedValueOnce([success, added].join("\n"));
  await state.handlePaste();
  finish(media(success));
  await parsing;
  await settle();
  expect(router.currentRoute.value.name).toBe("home");
  expect(state.batchInput).toBe([failed, added].join("\n"));
  expect(pending.items.map((item) => item.url)).toEqual([success]);
  expect(message.warning).toHaveBeenCalledWith({
    key: "home.batchComplete",
    params: { succeeded: 1, failed: 1 },
  });
});

test("Quick partial failure still routes to Downloads and marks failed preparation", async () => {
  const { state, router, pending } = await mountHome("quick");
  state.batchInput = [success, failed].join("\n");
  fetchVideoInfo.mockResolvedValueOnce(media(success)).mockResolvedValueOnce(null);
  await state.handleBatchSearch();
  await settle();
  expect(router.currentRoute.value.name).toBe("downloads");
  expect(state.batchInput).toBe("");
  expect(createPreparingTask.mock.calls.map(([url]) => url)).toEqual([success, failed]);
  expect(markPreparationError).toHaveBeenCalledExactlyOnceWith(failed);
  expect(launchDownload).toHaveBeenCalledTimes(1);
  expect(pending.items).toHaveLength(0);
});
