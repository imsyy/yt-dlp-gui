import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { createRenderer, getCurrentInstance, h, ssrContextKey } from "vue";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { createPinia, disposePinia } from "pinia";
import Home from "@/pages/Home.vue";
import ChannelArchive from "@/pages/toolbox/ChannelArchive.vue";
import { useArchiveBatchStore } from "@/stores/archiveBatch";
import { usePendingStore } from "@/stores/pending";
import type {
  ChannelVideoRecord,
  FetchedVideoData,
  HomeDownloadBehavior,
  QuickPreset,
} from "@/types";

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
    quickMaxHeight: 720,
    quickEmbedChapters: false,
    quickFfmpegArgs: "",
    outputTemplate: "%(title)s.%(ext)s",
    proxy: "",
    activeQuickPreset: undefined as QuickPreset | undefined,
  },
  fetchVideoInfo: vi.fn(),
  readText: vi.fn(),
  historyAdd: vi.fn(),
  createPreparingTask: vi.fn(),
  markPreparationError: vi.fn(),
  launchDownload: vi.fn(),
  message: { success: vi.fn(), warning: vi.fn(), error: vi.fn() },
}));

vi.mock("@tauri-apps/plugin-clipboard-manager", () => ({ readText, writeText: vi.fn() }));
vi.mock("@/composables/useChannelArchive", () => ({ useChannelArchive: () => ({}) }));
vi.mock("@/stores/setting", () => ({ useSettingStore: () => settings }));
vi.mock("@/stores/video", () => ({ useVideoStore: () => ({ fetching: false, fetchVideoInfo }) }));
vi.mock("@/stores/history", () => ({
  useHistoryStore: () => ({ urls: [], items: [], add: historyAdd }),
}));
vi.mock("@/composables/useDownloadLauncher", () => ({
  useDownloadLauncher: () => ({ createPreparingTask, markPreparationError, launchDownload }),
}));
vi.mock("@/locales", () => ({ default: { global: { t: (key: string) => key } } }));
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
  url: string;
  handleSearch: () => Promise<void>;
  handleKeydown: (event: KeyboardEvent) => void;
  isBusy: boolean;
  batchInput: string;
  batchParsing: boolean;
  handleBatchSearch: () => Promise<void>;
  handlePaste: () => Promise<void>;
  stageArchiveBatch: () => void;
  discardArchiveBatch: () => void;
}

interface ArchiveState {
  sendBatchToDownload: (videos: ChannelVideoRecord[]) => void;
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
  let archive!: ArchiveState;
  const Archive = {
    ...ChannelArchive,
    render: () => {
      archive = (getCurrentInstance() as unknown as { setupState: ArchiveState }).setupState;
      return null;
    },
  };
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", name: "home", component: Component },
      { path: "/pending", name: "pending", component: { render: () => null } },
      { path: "/downloads", name: "downloads", component: { render: () => null } },
      { path: "/archive", name: "toolbox-channel", component: Archive },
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
  const sendArchive = async (urls: string[]) => {
    await router.push({ name: "toolbox-channel" });
    await settle();
    archive.sendBatchToDownload(urls.map((url) => ({ url }) as ChannelVideoRecord));
    await settle();
  };
  return {
    get state() {
      return state;
    },
    router,
    pending: usePendingStore(pinia),
    archiveBatch: useArchiveBatchStore(pinia),
    sendArchive,
  };
};

beforeEach(() => {
  vi.resetAllMocks();
  Object.assign(settings, {
    homeMode: "batch",
    downloadDir: "/downloads",
    quickDownloadMode: "default",
    quickCustomArgs: "",
    quickEmbedChapters: false,
    quickMaxHeight: 720,
    quickFfmpegArgs: "",
    outputTemplate: "%(title)s.%(ext)s",
    proxy: "",
    activeQuickPreset: undefined,
  });
  vi.stubGlobal("window", {
    $message: message,
    $dialog: { warning: vi.fn(({ onPositiveClick }) => onPositiveClick()) },
  });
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

const archiveLinks = (count: number): string[] =>
  Array.from({ length: count }, (_, i) => `https://example.com/archive/${i}`);

test("Batch Paste appends distinct URLs without discarding a staged archive draft or exceeding the limit", async () => {
  const home = await mountHome();
  const links = archiveLinks(51);
  await home.sendArchive(links);
  expect(home.archiveBatch.remaining).toBe(1);
  const fullDraft = home.state.batchInput;

  readText.mockResolvedValueOnce(added);
  await home.state.handlePaste();
  expect(home.state.batchInput).toBe(fullDraft);
  expect(home.archiveBatch.remaining).toBe(1);
  expect(message.warning).toHaveBeenCalledWith({ key: "home.batchLimit", params: { count: 50 } });

  home.state.batchInput = links.slice(0, 49).join("\n");
  readText.mockResolvedValueOnce(`${links[0]}\n${added}`);
  await home.state.handlePaste();
  const updatedDraft = [...links.slice(0, 49), added].join("\n");
  expect(home.state.batchInput).toBe(updatedDraft);
  readText.mockResolvedValueOnce(added);
  await home.state.handlePaste();
  expect(home.state.batchInput).toBe(updatedDraft);
  expect(home.archiveBatch.remaining).toBe(1);
});

test("Quick batch retains unattempted URLs pasted after returning from Downloads", async () => {
  const home = await mountHome("quick");
  home.state.batchInput = [success, failed].join("\n");
  let finish!: (data: FetchedVideoData) => void;
  fetchVideoInfo
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    )
    .mockResolvedValueOnce(null);
  const parsing = home.state.handleBatchSearch();
  await settle();
  expect(home.router.currentRoute.value.name).toBe("downloads");
  await home.router.push({ name: "home" });
  await settle();
  readText.mockResolvedValueOnce(added);
  await home.state.handlePaste();
  finish(media(success));
  await parsing;
  await settle();
  expect(home.state.batchInput).toBe(added);
  expect(createPreparingTask.mock.calls.map(([url]) => url)).toEqual([success, failed]);
  expect(markPreparationError).toHaveBeenCalledExactlyOnceWith(failed);
  expect(launchDownload).toHaveBeenCalledTimes(1);
});

test("Archive Send stages at most 50 URLs, retains the rest across navigation, and never starts parsing on its own", async () => {
  const home = await mountHome();
  const links = archiveLinks(51);
  home.state.batchInput = added;
  await home.sendArchive([...links, links[0], added]);

  expect(home.router.currentRoute.value.query).toEqual({});
  expect(home.state.batchInput.split("\n")).toEqual([added, ...links.slice(0, 49)]);
  expect(home.archiveBatch.remaining).toBe(2);
  expect(fetchVideoInfo).not.toHaveBeenCalled();

  fetchVideoInfo.mockImplementation(async (url: string) => media(url));
  await home.state.handleBatchSearch();
  await settle();
  expect(home.router.currentRoute.value.name).toBe("pending");
  expect(home.pending.items).toHaveLength(50);

  // The original archive URLs are not appended twice when the selection is sent again.
  await home.sendArchive([...links, links[49]]);
  expect(home.state.batchInput.split("\n")).toEqual(links.slice(49));
  expect(home.archiveBatch.remaining).toBe(0);
  expect(fetchVideoInfo).toHaveBeenCalledTimes(50);

  await home.state.handleBatchSearch();
  expect(home.pending.items.map((item) => item.url)).toEqual([added, ...links]);
});

test("Archive batch retries failed staged URLs without duplicating successful entries or manually submitted remaining URLs", async () => {
  const home = await mountHome();
  const links = archiveLinks(52);
  await home.sendArchive(links);
  expect(home.state.batchInput.split("\n")).toEqual(links.slice(0, 50));

  fetchVideoInfo.mockImplementation(async (url: string) => (url === links[2] ? null : media(url)));
  await home.state.handleBatchSearch();
  expect(home.state.batchInput).toBe(links[2]);
  expect(home.archiveBatch.remaining).toBe(2);

  // A remaining archive URL can also arrive manually; submitting it removes it from the backlog.
  home.state.batchInput += `\n${links[51]}`;
  fetchVideoInfo.mockImplementation(async (url: string) => media(url));
  await home.state.handleBatchSearch();
  await settle();
  expect(home.archiveBatch.remaining).toBe(1);
  await home.router.push({ name: "home" });
  await settle();

  home.state.stageArchiveBatch();
  expect(home.state.batchInput).toBe(links[50]);
  expect(home.archiveBatch.remaining).toBe(0);
  await home.state.handleBatchSearch();
  expect(home.pending.items).toHaveLength(52);
  expect(new Set(home.pending.items.map((item) => item.url)).size).toBe(52);
});

test("An exactly full batch preserves the manual draft and lets the user discard only the archive remainder", async () => {
  const home = await mountHome();
  const manual = archiveLinks(50).join("\n");
  home.state.batchInput = manual;
  await home.sendArchive([added]);
  expect(home.archiveBatch.stageCount).toBe(0);
  expect(home.archiveBatch.remaining).toBe(1);
  expect(home.state.batchInput).toBe(manual);
  home.state.stageArchiveBatch();
  expect(home.state.batchInput).toBe(manual);
  home.state.discardArchiveBatch();
  expect(home.archiveBatch.remaining).toBe(0);
  expect(home.state.batchInput).toBe(manual);

  home.state.batchInput = "";
  await home.sendArchive(archiveLinks(50));
  expect(home.state.batchInput).toBe(manual);
  expect(home.archiveBatch.remaining).toBe(0);
  expect(fetchVideoInfo).not.toHaveBeenCalled();
});

test("retrying preparation prefills Home without starting Quick Download or clearing its batch draft", async () => {
  const home = await mountHome("quick");
  home.state.batchInput = added;
  await home.router.push({ name: "downloads" });
  await settle();
  await home.router.push({
    name: "home",
    query: { url: failed, mode: "standard", prefill: "1" },
  });
  await settle();
  expect(home.state.url).toBe(failed);
  expect(home.state.batchInput).toBe(added);
  expect(fetchVideoInfo).not.toHaveBeenCalled();
  expect(createPreparingTask).not.toHaveBeenCalled();
  fetchVideoInfo.mockResolvedValueOnce(media(failed));
  await home.state.handleSearch();
  await settle();
  expect(createPreparingTask).toHaveBeenCalledExactlyOnceWith(failed, expect.any(Object));
  expect(launchDownload).toHaveBeenCalledTimes(1);
  expect(home.router.currentRoute.value.name).toBe("downloads");
});

test("single Quick submit stays exclusive across preparation and navigation, then permits another submit", async () => {
  const home = await mountHome("quick");
  settings.homeMode = "standard";
  home.state.url = success;
  let finishPreparation!: (id: string) => void;
  let finishLaunch!: (result: string) => void;
  createPreparingTask.mockImplementationOnce(
    () =>
      new Promise<string>((resolve) => {
        finishPreparation = resolve;
      }),
  );
  launchDownload.mockImplementationOnce(
    () =>
      new Promise<string>((resolve) => {
        finishLaunch = resolve;
      }),
  );
  fetchVideoInfo.mockResolvedValue(media(success));

  const submission = home.state.handleSearch();
  home.state.handleKeydown({ key: "Enter" } as KeyboardEvent);
  expect(createPreparingTask).toHaveBeenCalledTimes(1);
  expect(home.state.isBusy).toBe(true);
  finishPreparation("prepare_first");
  await settle();
  expect(home.router.currentRoute.value.name).toBe("downloads");
  expect(launchDownload).toHaveBeenCalledTimes(1);

  await home.router.push({ name: "home" });
  await settle();
  home.state.url = success;
  expect(home.state.isBusy).toBe(true);
  await home.state.handleSearch();
  expect(createPreparingTask).toHaveBeenCalledTimes(1);

  finishLaunch("failed");
  await submission;
  expect(home.state.isBusy).toBe(false);
  await home.state.handleSearch();
  expect(createPreparingTask).toHaveBeenCalledTimes(2);
  expect(fetchVideoInfo).toHaveBeenCalledTimes(2);
  expect(launchDownload).toHaveBeenCalledTimes(2);
});

test.each(["standard", "batch"] as const)(
  "Quick %s preserves submitted options during preparation and analysis",
  async (mode) => {
    const home = await mountHome("quick");
    settings.homeMode = mode;
    const urls = mode === "batch" ? [success, failed] : [success];
    home.state.batchInput = urls.join("\n");
    home.state.url = success;
    Object.assign(settings, {
      quickDownloadMode: "video",
      quickCustomArgs: "--sleep-requests 2",
      quickEmbedChapters: true,
      quickFfmpegArgs: "-threads 2",
    });
    createPreparingTask.mockImplementationOnce(async (url: string) => {
      Object.assign(settings, {
        downloadDir: "/new",
        quickDownloadMode: "audio",
        quickMaxHeight: 2160,
        quickCustomArgs: "--sleep-requests 5",
        quickEmbedChapters: false,
        quickFfmpegArgs: "-threads 4",
        outputTemplate: "%(id)s.%(ext)s",
        proxy: "http://localhost:8080",
      });
      return url;
    });
    fetchVideoInfo.mockImplementation(async (url: string, options) => ({
      ...media(url),
      analysisCustomArgs: options.customArgs,
      videoFormats: [2160, 720].map((height) => ({
        format_id: String(height),
        ext: "mp4",
        resolution: String(height),
        height,
        width: (height * 16) / 9,
        fps: 30,
        vcodec: "h264",
        acodec: "none",
        filesize: null,
        filesize_approx: null,
        format_note: "",
        tbr: null,
        abr: null,
      })),
    }));
    if (mode === "batch") await home.state.handleBatchSearch();
    else await home.state.handleSearch();

    expect(fetchVideoInfo.mock.calls.map(([, options]) => options.customArgs)).toEqual(
      urls.map(() => "--sleep-requests 2"),
    );
    expect(fetchVideoInfo.mock.calls.map(([, options]) => options.proxy)).toEqual(
      urls.map(() => null),
    );
    expect(launchDownload).toHaveBeenCalledTimes(urls.length);
    for (const [item, , preferences] of launchDownload.mock.calls) {
      expect(item).toMatchObject({
        downloadMode: "video",
        selectedVideoFormat: "720",
        customArgs: "--sleep-requests 2",
        embedChapters: true,
        ffmpegArgs: "-threads 2",
      });
      expect(preferences).toMatchObject({
        downloadDir: "/downloads",
        outputTemplate: "%(title)s.%(ext)s",
      });
    }

    await home.router.push({ name: "home" });
    await settle();
    home.state.url = added;
    settings.homeMode = "standard";
    await home.state.handleSearch();
    expect(launchDownload.mock.lastCall?.[0]).toMatchObject({
      downloadMode: "audio",
      customArgs: "--sleep-requests 5",
      embedChapters: false,
    });
    expect(launchDownload.mock.lastCall?.[2]).toMatchObject({
      downloadDir: "/new",
      proxy: "http://localhost:8080",
    });
  },
);

const recipeOptions = (): QuickPreset["options"] => ({
  downloadDir: "/recipe",
  outputTemplate: "%(id)s.%(ext)s",
  filenamePrefix: "",
  filenameSuffix: "",
  preferredVideoCodec: "h264",
  preferredAudioCodec: "all",
  quickDownloadMode: "default",
  quickMaxHeight: 480,
  quickPreferredFps: 0,
  quickEmbedThumbnail: false,
  quickWriteThumbnail: false,
  quickWriteDescription: false,
  quickEmbedMetadata: false,
  quickEmbedChapters: true,
  quickSponsorblockRemove: false,
  quickNoMerge: false,
  quickRecodeFormat: "",
  quickRemuxFormat: "",
  quickLimitRate: "",
  quickFfmpegArgs: "",
  quickCustomArgs: "--sleep-requests 3",
  audioConvertFormat: "",
  audioQuality: "",
  subtitleMode: "none",
});

test("a capped template rejects a playlist rather than starting an unrestricted download", async () => {
  const home = await mountHome("quick");
  settings.activeQuickPreset = { id: "custom", name: "480p", options: recipeOptions() };
  home.state.batchInput = partial;
  fetchVideoInfo.mockResolvedValueOnce(media(partial, true));
  await home.state.handleBatchSearch();
  expect(launchDownload).not.toHaveBeenCalled();
  expect(markPreparationError).toHaveBeenCalledWith(partial, {
    key: "home.recipePlaylistUnsupported",
    params: undefined,
  });
});

test("a batch uses the selected named template even if it changes before preparation finishes", async () => {
  const home = await mountHome("quick");
  settings.defaultCustomArgs = "--sleep-requests 1";
  settings.activeQuickPreset = { id: "custom", name: "480p", options: recipeOptions() };
  home.state.batchInput = [success, added].join("\n");
  createPreparingTask.mockImplementationOnce(async (url: string) => {
    settings.activeQuickPreset!.options.quickDownloadMode = "audio";
    settings.activeQuickPreset!.options.downloadDir = "/changed";
    return url;
  });
  fetchVideoInfo.mockImplementation(async (url: string) => ({
    ...media(url),
    videoFormats: [
      {
        format_id: "480",
        ext: "mp4",
        resolution: "480p",
        height: 480,
        width: 854,
        vcodec: "h264",
        acodec: "aac",
      },
    ],
  }));
  await home.state.handleBatchSearch();
  expect(launchDownload).toHaveBeenCalledTimes(2);
  expect(fetchVideoInfo.mock.calls.map(([, options]) => options.customArgs)).toEqual([
    "--sleep-requests 1",
    "--sleep-requests 1",
  ]);
  for (const [item, , preferences] of launchDownload.mock.calls) {
    expect(item).toMatchObject({
      selectedVideoFormat: "480",
      maxVideoResolution: 480,
      downloadMode: "default",
      customArgs: "--sleep-requests 3",
      embedChapters: true,
    });
    expect(preferences.downloadDir).toBe("/recipe");
  }
});
