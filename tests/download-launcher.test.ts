import { beforeEach, expect, test, vi } from "vitest";
import { invoke } from "@tauri-apps/api/core";
import { useDownloadLauncher } from "@/composables/useDownloadLauncher";
import type { PendingItem } from "@/types";
import { captureDownloadPreferences } from "@/utils/download-preferences";
import { useSettingStore } from "@/stores/setting";

const { status, addTask, updateTask, tasks, settings } = vi.hoisted(() => ({
  settings: {
    downloadDir: "C:/Downloads",
    outputTemplate: "%(title)s.%(ext)s",
    filenamePrefix: "",
    filenameSuffix: "",
    proxy: "",
    noOverwrites: false,
  },
  status: { showFfmpegSetupModal: false },
  addTask: vi.fn(),
  updateTask: vi.fn(),
  tasks: [] as { id: string; status: string; error?: string }[],
}));
vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn() }));
vi.mock("vue-i18n", () => ({ useI18n: () => ({ t: (key: string) => key }) }));
vi.mock("@/stores/setting", () => ({
  useSettingStore: () => settings,
}));
vi.mock("@/stores/status", () => ({ useStatusStore: () => status }));
vi.mock("@/stores/download", () => ({
  useDownloadStore: () => ({ addTask, updateTask, tasks }),
}));
vi.mock("@/stores/video", () => ({
  useVideoStore: () => ({ getCookieArgs: async () => ({ cookieFile: null, cookieBrowser: null }) }),
}));

beforeEach(() => {
  vi.clearAllMocks();
  Object.assign(settings, {
    downloadDir: "C:/Downloads",
    outputTemplate: "%(title)s.%(ext)s",
    filenamePrefix: "",
    filenameSuffix: "",
    proxy: "",
    noOverwrites: false,
  });
  addTask.mockReset();
  addTask.mockResolvedValue("started");
  tasks.splice(0);
  status.showFfmpegSetupModal = false;
  vi.mocked(invoke).mockResolvedValue({ installed: true, runnable: false });
});

const processingOptions: Partial<PendingItem>[] = [
  { downloadMode: "default", selectedVideoFormat: "137", selectedAudioFormat: "140" },
  { downloadMode: "default", selectedVideoFormat: "137" },
  { downloadMode: "default", selectedAudioFormat: "en+es" },
  { downloadMode: "audio", extractAudio: true },
  { downloadMode: "video", startTime: new Date(2026, 0, 1, 0, 0, 10).getTime() },
  { downloadMode: "video", remuxFormat: "mkv" },
];

const createItem = (options: Partial<PendingItem> = {}): PendingItem => ({
  id: "test",
  createdAt: 0,
  url: "https://example.com/video",
  videoInfo: {
    title: "Video",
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
  isPlaylist: false,
  playlistEntries: [],
  selectedPlaylistItems: [],
  downloadMode: "default",
  selectedVideoFormat: "",
  selectedAudioFormat: "",
  startTime: null,
  endTime: null,
  embedSubs: false,
  embedThumbnail: false,
  writeThumbnail: false,
  writeDescription: false,
  embedMetadata: false,
  embedChapters: false,
  sponsorblockRemove: false,
  extractAudio: false,
  audioConvertFormat: "",
  noMerge: false,
  recodeFormat: "",
  remuxFormat: "",
  limitRate: "",
  ffmpegArgs: "",
  customArgs: "",
  analysisCustomArgs: "",
  titleRegex: "",
  titleReplacement: "",
  selectedSubtitles: [],
  liveFromStart: false,
  ...options,
});

test.each(processingOptions)(
  "rejects installed but unusable FFmpeg for $downloadMode processing",
  async (options) => {
    const item = createItem(options);
    const result = await useDownloadLauncher().launchDownload(item);
    expect(result).toBe("missing-ffmpeg");
    expect(status.showFfmpegSetupModal).toBe(true);
    expect(invoke).toHaveBeenCalledExactlyOnceWith("get_ffmpeg_status");
    expect(addTask).not.toHaveBeenCalled();
  },
);

test.each([
  { ffmpegArgs: "", customArgs: "" },
  { ffmpegArgs: "", customArgs: "--sleep-requests 2" },
  { ffmpegArgs: "-threads 2", customArgs: "" },
])(
  "downloads an existing combined file without inferring FFmpeg from arbitrary arguments",
  async (args) => {
    const item = createItem({
      ...args,
      selectedVideoFormat: "combined",
      videoFormats: [
        {
          format_id: "combined",
          ext: "mp4",
          resolution: "720p",
          height: 720,
          width: 1280,
          fps: 30,
          vcodec: "h264",
          acodec: "aac",
          filesize: null,
          filesize_approx: null,
          format_note: "",
          tbr: null,
          abr: null,
        },
      ],
    });
    expect(await useDownloadLauncher().launchDownload(item)).toBe("started");
    expect(invoke).not.toHaveBeenCalledWith("get_ffmpeg_status");
    expect(addTask).toHaveBeenCalledWith(
      expect.objectContaining({
        status: "queued",
        params: expect.objectContaining({
          videoHasAudio: true,
          ffmpegArgs: args.ffmpegArgs || null,
          customArgs: args.customArgs || null,
        }),
      }),
      undefined,
    );
  },
);

test("downloads audio-only sources in default mode without requiring FFmpeg", async () => {
  const item = createItem({ selectedAudioFormat: "audio-only" });
  expect(await useDownloadLauncher().launchDownload(item)).toBe("started");
  expect(invoke).not.toHaveBeenCalledWith("get_ffmpeg_status");
  expect(addTask).toHaveBeenCalledWith(
    expect.objectContaining({
      params: expect.objectContaining({ videoFormat: null, audioFormat: "audio-only" }),
    }),
    undefined,
  );
});

test("separate audio tracks bypass FFmpeg when merging is disabled", async () => {
  expect(
    await useDownloadLauncher().launchDownload(
      createItem({ selectedAudioFormat: "en+es", noMerge: true }),
    ),
  ).toBe("started");
  expect(invoke).not.toHaveBeenCalledWith("get_ffmpeg_status");
});

test("the launcher delegates queued submissions and never starts a second process itself", async () => {
  addTask.mockResolvedValue("queued");
  const result = await useDownloadLauncher().launchDownload(createItem());
  expect(result).toBe("queued");
  expect(addTask).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ status: "queued" }),
    undefined,
  );
  expect(invoke).not.toHaveBeenCalledWith("start_download", expect.anything());
});

test("queues a clip near the end with no explicit end time", async () => {
  vi.mocked(invoke).mockResolvedValue({ installed: true, runnable: true });
  const item = createItem({
    startTime: new Date(2026, 0, 1, 0, 0, 45).getTime(),
  });
  expect(await useDownloadLauncher().launchDownload(item)).toBe("started");
  expect(addTask).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({
      params: expect.objectContaining({ startTime: 45, endTime: null }),
    }),
    undefined,
  );
});

test.each([undefined, false, true])(
  "the launcher preserves the optional keyframe-cut choice: %s",
  async (forceKeyframesAtCuts) => {
    vi.mocked(invoke).mockResolvedValue({ installed: true, runnable: true });
    const item = createItem({
      startTime: new Date(2026, 0, 1, 0, 0, 10).getTime(),
      endTime: new Date(2026, 0, 1, 0, 0, 20).getTime(),
      forceKeyframesAtCuts,
    });
    expect(await useDownloadLauncher().launchDownload(item)).toBe("started");
    expect(addTask).toHaveBeenCalledWith(
      expect.objectContaining({
        params: expect.objectContaining({
          startTime: 10,
          endTime: 20,
          forceKeyframesAtCuts: Boolean(forceKeyframesAtCuts),
        }),
      }),
      undefined,
    );
  },
);

test("preparing task replacement uses the same persistence and scheduling entry", async () => {
  expect(await useDownloadLauncher().launchDownload(createItem(), "preparing")).toBe("started");
  expect(addTask).toHaveBeenCalledWith(expect.objectContaining({ status: "queued" }), "preparing");
  expect(invoke).not.toHaveBeenCalledWith("db_delete_task", expect.anything());
});

test("a store startup failure remains available for diagnostics and is shown to the user", async () => {
  const message = { error: vi.fn() };
  vi.stubGlobal("window", { $message: message });
  addTask.mockImplementation(async (task: { id: string }) => {
    tasks.push({ id: task.id, status: "error", error: "cannot start download" });
    return "failed";
  });
  try {
    expect(await useDownloadLauncher().launchDownload(createItem())).toBe("failed");
    expect(message.error).toHaveBeenCalledWith("cannot start download");
    expect(tasks).toHaveLength(1);
    expect(invoke).not.toHaveBeenCalledWith("db_delete_task", expect.anything());
  } finally {
    vi.unstubAllGlobals();
  }
});

test("queues the snapshotted title rule, including an empty replacement", async () => {
  const pattern = String.raw`^prefix\s+`;
  const item = createItem({ titleRegex: pattern, titleReplacement: "" });
  expect(await useDownloadLauncher().launchDownload(item)).toBe("started");
  expect(addTask).toHaveBeenCalledWith(
    expect.objectContaining({
      params: expect.objectContaining({ titleRegex: pattern, titleReplacement: "" }),
    }),
    undefined,
  );
});

test("queues the original processing arguments even when fields change during FFmpeg preflight", async () => {
  let completePreflight!: (value: unknown) => void;
  vi.mocked(invoke).mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        completePreflight = resolve;
      }),
  );
  const item = createItem({
    selectedVideoFormat: "137",
    selectedAudioFormat: "140",
    ffmpegArgs: "-threads 2",
    customArgs: "--sleep-requests 3",
  });
  const launch = useDownloadLauncher().launchDownload(item);
  item.ffmpegArgs = "";
  item.customArgs = "";
  completePreflight({ installed: true, runnable: true });
  expect(await launch).toBe("started");
  expect(invoke).toHaveBeenCalledWith("get_ffmpeg_status");
  expect(addTask).toHaveBeenCalledWith(
    expect.objectContaining({
      params: expect.objectContaining({
        ffmpegArgs: "-threads 2",
        customArgs: "--sleep-requests 3",
      }),
    }),
    undefined,
  );
});

test("a missing capped video selection cannot submit an unrestricted download", async () => {
  const warning = vi.fn();
  vi.stubGlobal("window", { $message: { warning } });
  const item = createItem({
    downloadMode: "video",
    standardVideoQuality: { maxHeight: 1080, preferredCodec: "all", manualSelection: false },
  });
  try {
    expect(await useDownloadLauncher().launchDownload(item)).toBe("failed");
    expect(warning).toHaveBeenCalledWith("detail.standardQualityNoMatch");
    expect(addTask).not.toHaveBeenCalled();
    item.downloadMode = "audio";
    item.selectedAudioFormat = "audio-only";
    expect(await useDownloadLauncher().launchDownload(item)).toBe("started");
    expect(addTask).toHaveBeenCalledWith(
      expect.objectContaining({
        params: expect.objectContaining({ downloadMode: "audio", audioFormat: "audio-only" }),
      }),
      undefined,
    );
  } finally {
    vi.unstubAllGlobals();
  }
});

test("Quick launcher keeps the submitted destination, template and overwrite policy", async () => {
  const preferences = captureDownloadPreferences(useSettingStore());
  const launcher = useDownloadLauncher();
  Object.assign(settings, {
    downloadDir: "D:/Other",
    outputTemplate: "%(id)s.%(ext)s",
    proxy: "http://localhost:8080",
    noOverwrites: true,
  });
  const preparing = await launcher.createPreparingTask("https://example.com/video", preferences);
  expect(addTask.mock.lastCall?.[0].params).toMatchObject({
    downloadDir: "C:/Downloads",
    proxy: null,
    noOverwrites: false,
  });
  expect(await launcher.launchDownload(createItem(), preparing, preferences)).toBe("started");
  expect(addTask.mock.lastCall?.[0].params).toMatchObject({
    downloadDir: "C:/Downloads",
    outputTemplate: "%(title)s.%(ext)s",
    proxy: null,
    noOverwrites: false,
  });
});

test("a failed capped Quick selection leaves a useful persisted error instead of preparing forever", async () => {
  const warning = vi.fn();
  vi.stubGlobal("window", { $message: { warning } });
  const item = createItem({
    downloadMode: "video",
    standardVideoQuality: { maxHeight: 480, preferredCodec: "all", manualSelection: false },
    maxVideoResolution: 480,
  });
  tasks.push({ id: "prepare_one", status: "preparing" });
  try {
    expect(await useDownloadLauncher().launchDownload(item, "prepare_one")).toBe("failed");
    expect(updateTask).toHaveBeenCalledWith(
      expect.objectContaining({
        id: "prepare_one",
        status: "error",
        error: "detail.standardQualityNoMatch",
      }),
    );
    expect(addTask).not.toHaveBeenCalled();
  } finally {
    vi.unstubAllGlobals();
  }
});

test("named video-only recipes reject combined-only selections without enqueuing", async () => {
  const warning = vi.fn();
  vi.stubGlobal("window", { $message: { warning } });
  try {
    const item = createItem({
      downloadMode: "video",
      strictVideoOnly: true,
      selectedVideoFormat: "combined",
      videoFormats: [
        {
          format_id: "combined",
          vcodec: "h264",
          acodec: "aac",
        } as PendingItem["videoFormats"][number],
      ],
    });
    tasks.push({ id: "prepare_video", status: "preparing" });
    expect(await useDownloadLauncher().launchDownload(item, "prepare_video")).toBe("failed");
    expect(updateTask).toHaveBeenCalledWith(
      expect.objectContaining({ status: "error", error: "home.recipeVideoOnlyNoMatch" }),
    );
    expect(addTask).not.toHaveBeenCalled();
  } finally {
    vi.unstubAllGlobals();
  }
});
