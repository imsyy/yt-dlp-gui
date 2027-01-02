import { beforeEach, expect, test, vi } from "vitest";
import { createPinia, disposePinia, setActivePinia } from "pinia";
import { createPersistedState } from "pinia-plugin-persistedstate";
import {
  PROCESSING_DEFAULTS,
  PROCESSING_NONE,
  processingPresetKey,
  useSettingStore,
} from "@/stores/setting";
import { createPendingItem, usePendingStore } from "@/stores/pending";
import { getPlaylistDownloadOptions } from "@/utils/playlist";
import { normalizeTaskParams } from "@/utils/taskParams";
import { normalizeVideoFormat } from "@/utils/normalizer";
import {
  captureDownloadPreferences,
  createQuickPresetOptions,
  quickAnalysisArgs,
} from "@/utils/download-preferences";
import type { FetchedVideoData, VideoFormat } from "@/types";

vi.mock("@/locales", () => ({ resolveLocale: () => "en-US", setI18nLocale: vi.fn() }));

const data: FetchedVideoData = {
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
};

beforeEach(() => setActivePinia(createPinia()));

test("new standard tasks use the configured default mode and can reset to default", () => {
  const settings = useSettingStore();
  expect(createPendingItem(data).downloadMode).toBe("default");
  expect(createPendingItem(data).forceKeyframesAtCuts).toBe(false);
  settings.defaultDownloadMode = "audio";
  const existing = createPendingItem(data);
  expect(existing.downloadMode).toBe("audio");
  settings.defaultDownloadMode = "video";
  expect(createPendingItem(data).downloadMode).toBe("video");
  settings.defaultDownloadMode = "default";
  expect(createPendingItem(data).downloadMode).toBe("default");
  expect(existing.downloadMode).toBe("audio");
});

test("quick tasks retain their separate download preset", () => {
  const settings = useSettingStore();
  settings.defaultDownloadMode = "audio";
  settings.quickDownloadMode = "video";
  expect(createPendingItem(data, true).downloadMode).toBe("video");
});

test("new playlist tasks select extractor indices including gaps", () => {
  const item = createPendingItem({
    ...data,
    isPlaylist: true,
    playlistEntries: [
      { id: "two", title: "Second", duration: 60, url: "", playlist_index: 2 },
      { id: "five", title: "Fifth", duration: 60, url: "", playlist_index: 5 },
    ],
  });
  expect(item.selectedPlaylistItems).toEqual([2, 5]);
});

const format = (id: string): VideoFormat => ({
  format_id: id,
  ext: "mp4",
  resolution: "",
  height: null,
  width: null,
  fps: null,
  vcodec: "none",
  acodec: "none",
  filesize: null,
  filesize_approx: null,
  format_note: "",
  tbr: null,
  abr: null,
});

test("refresh retains selected formats and playlist entries when they remain available", () => {
  const store = usePendingStore();
  const refreshed = {
    ...data,
    videoFormats: [format("v1"), format("v2")],
    audioFormats: [format("a1"), format("a2"), format("a3")],
    isPlaylist: true,
    playlistEntries: [2, 5, 7].map((index) => ({
      id: String(index),
      selectionKey: String(index),
      title: String(index),
      url: "",
      duration: 60,
      playlist_index: index,
    })),
  };
  const id = store.add(refreshed);
  const item = store.activeItem!;
  item.selectedVideoFormat = "v2";
  item.selectedAudioFormat = "a2+a3";
  item.selectedPlaylistItems = [5];
  item.customArgs = "--sleep-requests 2";
  store.refresh(id, refreshed);
  expect(item.selectedVideoFormat).toBe("v2");
  expect(item.selectedAudioFormat).toBe("a2+a3");
  expect(item.selectedPlaylistItems).toEqual([5]);
  expect(item.customArgs).toBe("--sleep-requests 2");

  store.refresh(id, { ...refreshed, videoFormats: [format("v3")], audioFormats: [format("a3")] });
  expect(item.selectedVideoFormat).toBe("v3");
  expect(item.selectedAudioFormat).toBe("a3");
});

test("refresh does not silently select other episodes when selected ones disappear", () => {
  const store = usePendingStore();
  const id = store.add({
    ...data,
    isPlaylist: true,
    playlistEntries: [{ id: "2", title: "Two", url: "", duration: 60, playlist_index: 2 }],
  });
  store.refresh(id, {
    ...data,
    isPlaylist: true,
    playlistEntries: [{ id: "5", title: "Five", url: "", duration: 60, playlist_index: 5 }],
  });
  expect(store.activeItem!.selectedPlaylistItems).toEqual([]);
});

const codecData = (): FetchedVideoData => ({
  ...data,
  videoFormats: [
    { ...format("av1-2160"), vcodec: "av01.0.12M.08", height: 2160 },
    { ...format("vp9-1080"), vcodec: "vp09.00.40.08", height: 1080 },
    { ...format("h264-720"), vcodec: "avc1.64001f", height: 720 },
  ],
  audioFormats: [
    { ...format("opus"), acodec: "opus" },
    { ...format("aac"), acodec: "mp4a.40.2" },
  ],
});

test("new tasks apply normalized video and audio codec preferences", () => {
  const settings = useSettingStore();
  settings.preferredVideoCodec = "h264";
  settings.preferredAudioCodec = "aac";
  const item = createPendingItem(codecData());
  expect(item.selectedVideoFormat).toBe("h264-720");
  expect(item.selectedAudioFormat).toBe("aac");
});

test("quick height limits take priority over the saved codec", () => {
  const settings = useSettingStore();
  settings.preferredVideoCodec = "av1";
  settings.quickMaxHeight = 1080;
  expect(createPendingItem(codecData(), true).selectedVideoFormat).toBe("vp9-1080");
  settings.preferredVideoCodec = "h264";
  expect(createPendingItem(codecData(), true).selectedVideoFormat).toBe("h264-720");
});

test("unsupported codec preferences fall back without clearing the preference", () => {
  const settings = useSettingStore();
  settings.preferredVideoCodec = "hevc";
  settings.preferredAudioCodec = "vorbis";
  const item = createPendingItem(codecData());
  expect(item.selectedVideoFormat).toBe("av1-2160");
  expect(item.selectedAudioFormat).toBe("opus");
  expect(settings.preferredVideoCodec).toBe("hevc");
  expect(settings.preferredAudioCodec).toBe("vorbis");
  settings.preferredVideoCodec = "all";
  settings.preferredAudioCodec = "all";
  expect(createPendingItem(codecData()).selectedVideoFormat).toBe("av1-2160");
});

test("changed global codec preferences never reset an existing pending item or refresh", () => {
  const store = usePendingStore();
  const settings = useSettingStore();
  const source = codecData();
  const id = store.add(source);
  store.activeItem!.selectedVideoFormat = "vp9-1080";
  store.activeItem!.selectedAudioFormat = "opus+aac";
  settings.preferredVideoCodec = "h264";
  settings.preferredAudioCodec = "aac";
  expect(store.activeItem!.selectedVideoFormat).toBe("vp9-1080");
  store.refresh(id, { ...source, videoInfo: { ...source.videoInfo } });
  expect(store.activeItem!.selectedVideoFormat).toBe("vp9-1080");
  expect(store.activeItem!.selectedAudioFormat).toBe("opus+aac");
  expect(createPendingItem(source).selectedVideoFormat).toBe("h264-720");
});

test("codec preferences restore through the existing setting persistence", () => {
  const entries = new Map<string, string>();
  const storage = {
    getItem: (key: string) => entries.get(key) ?? null,
    setItem: (key: string, value: string) => {
      entries.set(key, value);
    },
  };
  const first = createPinia().use(createPersistedState({ storage }));
  createApp({}).use(first);
  const settings = useSettingStore(first);
  settings.preferredVideoCodec = "h264";
  settings.preferredAudioCodec = "aac";
  settings.$persist();
  disposePinia(first);

  const restored = createPinia().use(createPersistedState({ storage }));
  createApp({}).use(restored);
  expect(useSettingStore(restored).preferredVideoCodec).toBe("h264");
  expect(useSettingStore(restored).preferredAudioCodec).toBe("aac");
  disposePinia(restored);
});

test("preselects one matching subtitle only when the standard setting is enabled", () => {
  const settings = useSettingStore();
  const track = [{ ext: "vtt", url: "https://example.com/sub.vtt" }];
  const video = {
    ...data,
    videoInfo: {
      ...data.videoInfo,
      subtitles: { en: track, "en-US": track, live_chat: track },
      automatic_captions: { "en-US": track, fr: track },
    },
  };

  expect(createPendingItem(video).selectedSubtitles).toEqual([]);
  settings.autoSelectSubtitles = true;
  expect(createPendingItem(video).selectedSubtitles).toEqual(["sub:en-US"]);
  expect(createPendingItem(video, true).selectedSubtitles).toEqual([]);
  expect(createPendingItem({ ...video, isPlaylist: true }).selectedSubtitles).toEqual([]);

  settings.defaultDownloadMode = "audio";
  expect(createPendingItem(video).selectedSubtitles).toEqual([]);
});

test("uses a matching automatic subtitle or the generic language, without selecting other languages", () => {
  const settings = useSettingStore();
  settings.autoSelectSubtitles = true;
  const track = [{ ext: "vtt", url: "https://example.com/sub.vtt" }];
  const video = {
    ...data,
    videoInfo: {
      ...data.videoInfo,
      subtitles: { en: track, "en-US": [] },
      automatic_captions: { "en-US": track },
    },
  };

  expect(createPendingItem(video).selectedSubtitles).toEqual(["auto:en-US"]);
  video.videoInfo.automatic_captions["en-US"] = [];
  expect(createPendingItem(video).selectedSubtitles).toEqual(["sub:en"]);
  video.videoInfo.subtitles.en = [];
  expect(createPendingItem(video).selectedSubtitles).toEqual([]);
});

test("quick downloads prefer the selected frame rate within the quality limit", () => {
  const settings = useSettingStore();
  settings.quickMaxHeight = 1080;
  settings.preferredVideoCodec = "h264";

  const video = {
    ...data,
    videoFormats: [
      { ...format("4k60"), vcodec: "avc1", height: 2160, fps: 60 },
      { ...format("h264-30"), vcodec: "avc1", height: 1080, fps: 29.97 },
      { ...format("vp9-60"), vcodec: "vp9", height: 1080, fps: 59.94 },
    ],
  };

  expect(createPendingItem(video, true).selectedVideoFormat).toBe("h264-30");
  settings.quickPreferredFps = 60;
  expect(createPendingItem(video, true).selectedVideoFormat).toBe("vp9-60");
  expect(createPendingItem(video).selectedVideoFormat).toBe("4k60");
  settings.quickPreferredFps = 30;
  expect(createPendingItem(video, true).selectedVideoFormat).toBe("h264-30");

  settings.quickPreferredFps = 60;
  video.videoFormats.pop();
  expect(createPendingItem(video, true).selectedVideoFormat).toBe("h264-30");
});

test("normal, quick and refreshed items retain their original title rule", () => {
  const settings = useSettingStore();
  const store = usePendingStore();
  settings.titleRegex = String.raw`^prefix\s+`;
  settings.titleReplacement = "";
  const id = store.add(data);
  const quick = createPendingItem(data, true);
  settings.titleRegex = "";
  settings.titleReplacement = "new";
  store.refresh(id, data);
  expect(store.activeItem).toMatchObject({
    titleRegex: String.raw`^prefix\s+`,
    titleReplacement: "",
  });
  expect(quick).toMatchObject({ titleRegex: String.raw`^prefix\s+`, titleReplacement: "" });
  expect(createPendingItem(data).titleRegex).toBe("");
});

test("restored legacy tasks stay disabled and saved rules survive retries", () => {
  expect(normalizeTaskParams()).toMatchObject({ titleRegex: null, titleReplacement: null });
  const pattern = String.raw`^prefix\s+`;
  expect(normalizeTaskParams({ titleRegex: pattern, titleReplacement: "" })).toMatchObject({
    titleRegex: pattern,
    titleReplacement: "",
  });
});

test("refresh updates the incomplete playlist indicator without replacing the selection", () => {
  const store = usePendingStore();
  const playlist = {
    ...data,
    isPlaylist: true,
    playlistEntries: [
      { id: "3", selectionKey: "three", title: "Three", url: "", duration: 60, playlist_index: 3 },
    ],
  };
  const id = store.add({ ...playlist, playlistIncomplete: true });
  expect(store.activeItem?.playlistIncomplete).toBe(true);
  store.refresh(id, { ...playlist, playlistIncomplete: false });
  expect(store.activeItem?.playlistIncomplete).toBe(false);
  expect(store.activeItem?.selectedPlaylistItems).toEqual([3]);
});

test("single-video codec preference cannot replace original audio with a dub", () => {
  const settings = useSettingStore();
  settings.preferredAudioCodec = "aac";
  const original = {
    ...format("original"),
    language: "es",
    format_note: "original",
    acodec: "opus",
  };
  const dub = { ...format("dub"), language: "ru", format_note: "dubbed", acodec: "mp4a.40.2" };
  expect(createPendingItem({ ...data, audioFormats: [original, dub] }).selectedAudioFormat).toBe(
    "original",
  );
  const sameLanguage = { ...original, format_id: "same-language", acodec: "mp4a.40.2" };
  expect(
    createPendingItem({ ...data, audioFormats: [original, dub, sameLanguage] }).selectedAudioFormat,
  ).toBe("same-language");
});

test("normal, quick and refreshed playlists default to automatic audio per entry", () => {
  useSettingStore().preferredAudioCodec = "aac";
  const source = {
    ...codecData(),
    isPlaylist: true,
    playlistEntries: [
      { id: "first", title: "First", duration: 60, url: "", playlist_index: 1 },
      { id: "second", title: "Second", duration: 60, url: "", playlist_index: 2 },
    ],
  };
  const store = usePendingStore();
  const id = store.add(source);
  expect(store.activeItem?.selectedAudioFormat).toBe("");
  expect(createPendingItem(source, true).selectedAudioFormat).toBe("");
  store.refresh(id, source);
  expect(store.activeItem?.selectedAudioFormat).toBe("");
  store.activeItem!.selectedAudioFormat = "aac";
  store.refresh(id, source);
  expect(store.activeItem?.selectedAudioFormat).toBe("aac");
});

test("full refresh clears playlist overview and preserves selected entry numbers", () => {
  const store = usePendingStore();
  const overview = {
    ...data,
    playlistOverview: true,
    isPlaylist: true,
    playlistEntries: [
      { id: "one", selectionKey: "one", title: "One", duration: 60, url: "", playlist_index: 1 },
      {
        id: "three",
        selectionKey: "three",
        title: "Three",
        duration: 60,
        url: "",
        playlist_index: 3,
      },
    ],
  };
  const id = store.add(overview);
  store.activeItem!.selectedPlaylistItems = [3];
  store.refresh(id, { ...overview, playlistOverview: false });
  expect(store.activeItem?.playlistOverview).toBe(false);
  expect(store.activeItem?.selectedPlaylistItems).toEqual([3]);
});

test("refresh tracks the selected video after insertion and clears replaced positions", () => {
  const store = usePendingStore();
  const playlist = (...ids: string[]): FetchedVideoData => ({
    ...data,
    isPlaylist: true,
    playlistEntries: ids.map((id, i) => ({
      id,
      selectionKey: id,
      title: id,
      url: "",
      duration: 60,
      playlist_index: i + 1,
    })),
  });
  const id = store.add(playlist("A", "B"));
  store.activeItem!.selectedPlaylistItems = [2];
  expect(store.refresh(id, playlist("NEW", "A", "B"))).toBe(false);
  expect(store.activeItem!.selectedPlaylistItems).toEqual([3]);
  expect(
    getPlaylistDownloadOptions(true, store.activeItem!.selectedPlaylistItems)?.playlistItems,
  ).toBe("3");
  expect(store.refresh(id, playlist("NEW", "A", "C"))).toBe(true);
  expect(store.activeItem!.selectedPlaylistItems).toEqual([]);
  expect(getPlaylistDownloadOptions(true, store.activeItem!.selectedPlaylistItems)).toBeNull();
});

test("a playlist refresh returning a single item cannot enable a single download", () => {
  const store = usePendingStore();
  const id = store.add({
    ...data,
    isPlaylist: true,
    playlistEntries: [{ id: "B", selectionKey: "B", title: "B", url: "", duration: 60 }],
  });
  expect(store.refresh(id, data)).toBe(true);
  expect(store.activeItem).toMatchObject({
    isPlaylist: true,
    playlistEntries: [],
    selectedPlaylistItems: [],
  });
});

test("processing presets save literal pairs, reject duplicate or blank names, and support explicit empty arguments", () => {
  const settings = useSettingStore();
  settings.defaultFfmpegArgs = "-threads 2";
  settings.defaultCustomArgs = "--sleep-requests 2";
  const rawArgs = { ffmpegArgs: '-metadata title="A B"', customArgs: "  --sleep-requests 4  " };
  expect(settings.saveProcessingPreset("  Example  ", rawArgs)).toBe(true);
  expect(settings.saveProcessingPreset("Example", { ffmpegArgs: "", customArgs: "" })).toBe(false);
  expect(settings.saveProcessingPreset("   ", rawArgs)).toBe(false);
  expect(settings.saveProcessingPreset("Empty", { ffmpegArgs: "", customArgs: "" })).toBe(true);
  const selected = settings.getProcessingArgs(processingPresetKey("Example"))!;
  expect(selected).toEqual(rawArgs);
  selected.ffmpegArgs = "";
  expect(settings.getProcessingArgs(processingPresetKey("Example"))).toEqual(rawArgs);
  expect(settings.getProcessingArgs(PROCESSING_DEFAULTS)).toEqual({
    ffmpegArgs: "-threads 2",
    customArgs: "--sleep-requests 2",
  });
  expect(settings.getProcessingArgs(PROCESSING_NONE)).toEqual({ ffmpegArgs: "", customArgs: "" });
  expect(settings.getProcessingArgs(processingPresetKey("Empty"))).toEqual({
    ffmpegArgs: "",
    customArgs: "",
  });
});

test("a batch copies the selected arguments to pending items without altering metadata arguments or defaults", () => {
  const settings = useSettingStore();
  const pending = usePendingStore();
  settings.defaultCustomArgs = "--sleep-requests 2";
  settings.defaultFfmpegArgs = "-threads 2";
  const first = pending.add({ ...data, analysisCustomArgs: "--sleep-requests 3" });
  const playlist = pending.add({
    ...data,
    isPlaylist: true,
    playlistEntries: [{ id: "one", title: "One", url: "", duration: 60, playlist_index: 3 }],
    analysisCustomArgs: "",
  });
  const initial = pending.items.map(({ analysisCustomArgs }) => analysisCustomArgs);
  const args = { ffmpegArgs: "-crf 23", customArgs: "--sleep-interval 1" };
  settings.saveProcessingPreset("Example", args);
  pending.applyProcessingArgsToAll(settings.getProcessingArgs(processingPresetKey("Example"))!);
  expect(pending.items.map(({ ffmpegArgs, customArgs }) => ({ ffmpegArgs, customArgs }))).toEqual([
    args,
    args,
  ]);
  expect(pending.items.map(({ analysisCustomArgs }) => analysisCustomArgs)).toEqual(initial);
  expect(settings.defaultCustomArgs).toBe("--sleep-requests 2");
  expect(settings.defaultFfmpegArgs).toBe("-threads 2");
  expect(pending.items.find((item) => item.id === playlist)?.selectedPlaylistItems).toEqual([3]);
  settings.removeProcessingPreset("Example");
  expect(settings.getProcessingArgs(processingPresetKey("Example"))).toBeNull();
  expect(pending.items[0].customArgs).toBe(args.customArgs);
  Object.assign(pending.items[0], settings.getProcessingArgs(PROCESSING_NONE));
  pending.refresh(first, { ...data, analysisCustomArgs: initial[0] });
  expect(pending.items[0]).toMatchObject({
    ffmpegArgs: "",
    customArgs: "",
    analysisCustomArgs: initial[0],
  });
  expect(pending.items[1].customArgs).toBe(args.customArgs);
  expect(createPendingItem(data).customArgs).toBe("--sleep-requests 2");
});

test("named processing presets survive the existing settings persistence without affecting defaults", () => {
  const entries = new Map<string, string>([
    ["setting", JSON.stringify({ defaultCustomArgs: "--sleep-requests 1" })],
  ]);
  const storage = {
    getItem: (key: string) => entries.get(key) ?? null,
    setItem: (key: string, value: string) => {
      entries.set(key, value);
    },
  };
  const first = createPinia().use(createPersistedState({ storage }));
  createApp({}).use(first);
  const settings = useSettingStore(first);
  expect(settings.processingPresets).toEqual([]);
  settings.saveProcessingPreset("Empty", { ffmpegArgs: "", customArgs: "" });
  settings.saveProcessingPreset("Normal", {
    ffmpegArgs: "-threads 2",
    customArgs: "--sleep-requests 3",
  });
  settings.$persist();
  disposePinia(first);
  const restored = createPinia().use(createPersistedState({ storage }));
  createApp({}).use(restored);
  const recreated = useSettingStore(restored);
  expect(recreated.defaultCustomArgs).toBe("--sleep-requests 1");
  expect(recreated.getProcessingArgs(processingPresetKey("Empty"))).toEqual({
    ffmpegArgs: "",
    customArgs: "",
  });
  expect(recreated.getProcessingArgs(processingPresetKey("Normal"))).toEqual({
    ffmpegArgs: "-threads 2",
    customArgs: "--sleep-requests 3",
  });
  disposePinia(restored);
});

test("the opt-in standard quality cap ranks resolution before codec and never exceeds the cap", () => {
  const settings = useSettingStore();
  const source = {
    ...data,
    videoFormats: [
      { ...format("4k"), vcodec: "vp9", height: 2160 },
      { ...format("1080"), vcodec: "vp9", height: 1080 },
      { ...format("720"), vcodec: "avc1", height: 720 },
      { ...format("unknown"), vcodec: "avc1" },
    ],
  };
  settings.preferredVideoCodec = "h264";
  expect(createPendingItem(source).selectedVideoFormat).toBe("720");
  settings.standardMaxHeight = 1080;
  expect(createPendingItem(source).selectedVideoFormat).toBe("1080");
  expect(createPendingItem(source, true).selectedVideoFormat).toBe("720");
  expect(createPendingItem({ ...source, isPlaylist: true }).selectedVideoFormat).toBe("720");
  source.videoFormats.push({ ...format("1080-h264"), vcodec: "avc1", height: 1080 });
  expect(createPendingItem(source).selectedVideoFormat).toBe("1080-h264");
  settings.standardMaxHeight = 900;
  expect(createPendingItem(source).selectedVideoFormat).toBe("720");
  settings.standardMaxHeight = 360;
  expect(createPendingItem(source).selectedVideoFormat).toBe("");
});

test("refresh recalculates automatic quality from the original settings but retains valid manual selections", () => {
  const settings = useSettingStore();
  const store = usePendingStore();
  settings.standardMaxHeight = 1080;
  settings.preferredVideoCodec = "h264";
  const high = { ...format("4k"), vcodec: "vp9", height: 2160 };
  const hd = { ...format("1080"), vcodec: "vp9", height: 1080 };
  const hdAvc = { ...hd, format_id: "1080-h264", vcodec: "avc1" };
  const low = { ...format("720"), vcodec: "avc1", height: 720 };
  const source = { ...data, videoFormats: [high, low] };
  const id = store.add(source);
  const item = store.activeItem!;
  expect(item.selectedVideoFormat).toBe("720");

  settings.standardMaxHeight = 360;
  settings.preferredVideoCodec = "vp9";
  store.refresh(id, { ...source, videoFormats: [high, hd, hdAvc, low] });
  expect(item.selectedVideoFormat).toBe("1080-h264");

  item.selectedVideoFormat = "4k";
  item.standardVideoQuality!.manualSelection = true;
  store.refresh(id, { ...source, videoFormats: [high, hd] });
  expect(item.selectedVideoFormat).toBe("4k");
  store.refresh(id, { ...source, videoFormats: [hd, low] });
  expect(item.selectedVideoFormat).toBe("1080");
  expect(item.standardVideoQuality?.manualSelection).toBe(false);
  store.refresh(id, { ...source, videoFormats: [high] });
  expect(item.selectedVideoFormat).toBe("");
});

test("standard quality uses the short edge for portrait videos without changing Quick selection", () => {
  const settings = useSettingStore();
  settings.standardMaxHeight = 1080;
  settings.quickMaxHeight = 1080;
  settings.preferredVideoCodec = "h264";
  const portraitHigh = { ...format("portrait-1440"), height: 2560, width: 1440, vcodec: "avc1" };
  const portrait1080 = { ...format("portrait-1080"), height: 1920, width: 1080, vcodec: "vp9" };
  const portrait720 = { ...format("portrait-720"), height: 1280, width: 720, vcodec: "avc1" };
  const landscape720 = { ...format("landscape-720"), height: 720, width: 1280, vcodec: "avc1" };
  const unknownHeight = { ...format("unknown-height"), height: null, width: 1080, vcodec: "avc1" };
  const invalidHeight = { ...unknownHeight, format_id: "invalid-height", height: Infinity };
  const heightOnly = { ...format("height-only"), height: 480, width: null, vcodec: "avc1" };
  const source = {
    ...data,
    videoFormats: [portraitHigh, portrait1080, portrait720, landscape720, unknownHeight],
  };
  const pending = usePendingStore();
  const id = pending.add(source);
  expect(pending.activeItem?.selectedVideoFormat).toBe("portrait-1080");
  expect(createPendingItem(source, true).selectedVideoFormat).toBe("landscape-720");
  pending.refresh(id, { ...source, videoFormats: [portraitHigh, portrait720, unknownHeight] });
  expect(pending.activeItem?.selectedVideoFormat).toBe("portrait-720");
  pending.refresh(id, { ...source, videoFormats: [portraitHigh, unknownHeight, invalidHeight] });
  expect(pending.activeItem?.selectedVideoFormat).toBe("");
  expect(
    createPendingItem({ ...source, videoFormats: [heightOnly, unknownHeight] }).selectedVideoFormat,
  ).toBe("height-only");
  expect(normalizeVideoFormat(portrait1080).resolutionLabel).toBe("1080×1920");
});

test("named recipes snapshot their options without changing defaults or using download-only flags for analysis", () => {
  const settings = useSettingStore();
  settings.defaultCustomArgs = "--sleep-requests 2";
  settings.quickCustomArgs = "--sleep-requests 4";
  settings.downloadDir = "/global";
  const options = {
    ...createQuickPresetOptions(settings),
    downloadDir: "/recipe",
    quickCustomArgs: "",
    quickMaxHeight: 480,
    preferredVideoCodec: "h264",
  };
  const snapshot = captureDownloadPreferences(settings, options);
  options.downloadDir = "/changed";
  options.quickMaxHeight = 2160;
  const base = codecData();
  const item = createPendingItem(
    {
      ...base,
      videoFormats: [
        { ...base.videoFormats[0], format_id: "portrait", height: 854, width: 480, vcodec: "av1" },
        { ...base.videoFormats[0], format_id: "smaller", height: 480, width: 360, vcodec: "h264" },
      ],
    },
    true,
    snapshot,
  );
  expect(item.selectedVideoFormat).toBe("portrait");
  expect(item.maxVideoResolution).toBe(480);
  expect(item.customArgs).toBe("");
  expect(quickAnalysisArgs(snapshot)).toBe("--sleep-requests 2");
  expect(snapshot.downloadDir).toBe("/recipe");
  expect(settings.downloadDir).toBe("/global");
  expect(normalizeTaskParams({ maxVideoResolution: 480 }).maxVideoResolution).toBe(480);
});

test("an audio template converts directly from its chosen audio format and ignores hidden video options", () => {
  const settings = useSettingStore();
  const options = {
    ...createQuickPresetOptions(settings),
    quickDownloadMode: "audio" as const,
    audioConvertFormat: "opus",
    audioQuality: "128K",
    quickRecodeFormat: "mp4",
    quickRemuxFormat: "mkv",
    quickNoMerge: true,
    subtitleMode: "embed" as const,
  };
  const item = createPendingItem(codecData(), true, captureDownloadPreferences(settings, options));
  expect(item).toMatchObject({
    downloadMode: "audio",
    extractAudio: true,
    audioConvertFormat: "opus",
    audioQuality: "128K",
    recodeFormat: "",
    remuxFormat: "",
    noMerge: false,
    embedSubs: false,
  });
  expect(item.selectedAudioFormat).toBeTruthy();
});

test("named video-only recipes exclude combined streams regardless of the cap", () => {
  const settings = useSettingStore();
  const base = codecData();
  const silent = {
    ...base.videoFormats[0],
    format_id: "silent",
    height: 360,
    width: 640,
    acodec: "none",
  };
  const combined = {
    ...base.videoFormats[0],
    format_id: "combined",
    height: 480,
    width: 854,
    acodec: "aac",
  };
  const mixed = {
    ...base,
    videoFormats: [silent],
    videoInfo: { ...base.videoInfo, formats: [silent, combined] },
  };
  const options = {
    ...createQuickPresetOptions(settings),
    quickDownloadMode: "video" as const,
    quickMaxHeight: 480,
  };
  for (const max of [480, 0]) {
    const prefs = captureDownloadPreferences(settings, { ...options, quickMaxHeight: max });
    expect(createPendingItem(mixed, true, prefs)).toMatchObject({
      selectedVideoFormat: "silent",
      selectedAudioFormat: "",
      strictVideoOnly: true,
    });
    expect(
      createPendingItem({ ...mixed, videoFormats: [combined] }, true, prefs).selectedVideoFormat,
    ).toBe("");
  }
  expect(
    createPendingItem(
      mixed,
      true,
      captureDownloadPreferences(settings, { ...options, quickDownloadMode: "default" }),
    ).selectedVideoFormat,
  ).toBe("combined");
  expect(normalizeTaskParams({ strictVideoOnly: true }).strictVideoOnly).toBe(true);
});

test("named templates rank video quality consistently with or without a limit", () => {
  const settings = useSettingStore();
  const base = codecData();
  const high = {
    ...base.videoFormats[0],
    format_id: "high",
    height: 1080,
    width: 1920,
    vcodec: "av1",
  };
  const low = {
    ...base.videoFormats[0],
    format_id: "low",
    height: 480,
    width: 854,
    vcodec: "h264",
    acodec: "aac",
    tbr: 300,
  };
  const better = { ...low, format_id: "better", tbr: 900 };
  const unknown = { ...high, format_id: "unknown", height: null };
  const options = {
    ...createQuickPresetOptions(settings),
    preferredVideoCodec: "h264",
    quickDownloadMode: "default" as const,
  };
  const select = (max: number, formats: VideoFormat[]) =>
    createPendingItem(
      { ...base, videoFormats: [], videoInfo: { ...base.videoInfo, formats } },
      true,
      captureDownloadPreferences(settings, { ...options, quickMaxHeight: max }),
    ).selectedVideoFormat;
  const highCombined = { ...high, acodec: "aac" };
  const unknownCombined = { ...unknown, acodec: "aac" };
  for (const max of [0, 1080]) {
    expect(select(max, [low, unknownCombined, highCombined])).toBe("high");
  }
  for (const max of [0, 480]) {
    expect(select(max, [better, low])).toBe("better");
    expect(select(max, [low, better])).toBe("better");
  }
  expect(select(480, [highCombined, unknownCombined])).toBe("");
  expect(select(0, [unknownCombined])).toBe("unknown");
});

test("named templates compare video bitrate without treating muxed audio as video", () => {
  const settings = useSettingStore();
  const silent = {
    ...format("silent"),
    vcodec: "h264",
    height: 1080,
    width: 1920,
    fps: 30,
    vbr: 900,
    filesize: 900,
  };
  const muxed = {
    ...silent,
    format_id: "muxed",
    acodec: "aac",
    vbr: null,
    tbr: 1050,
    filesize: 1050,
  };
  const audio = { ...format("original-opus"), acodec: "opus", format_note: "original" };
  const select = (max: number, combined: VideoFormat, reverse = false, withAudio = true) =>
    createPendingItem(
      {
        ...data,
        videoFormats: reverse ? [combined, silent] : [silent, combined],
        audioFormats: withAudio ? [audio] : [],
      },
      true,
      captureDownloadPreferences(settings, {
        ...createQuickPresetOptions(settings),
        quickDownloadMode: "default",
        quickMaxHeight: max,
        preferredVideoCodec: "h264",
        preferredAudioCodec: "opus",
      }),
    );
  for (const max of [0, 1080]) {
    for (const reverse of [false, true]) {
      for (const combined of [muxed, { ...muxed, abr: 256 }, { ...muxed, vbr: 900 }]) {
        expect(select(max, combined, reverse)).toMatchObject({
          selectedVideoFormat: "silent",
          selectedAudioFormat: "original-opus",
        });
      }
      // Explicit video bitrate wins; total bytes do not break ties across stream types.
      expect(select(max, { ...muxed, vbr: 950, abr: 256 }, reverse)).toMatchObject({
        selectedVideoFormat: "muxed",
        selectedAudioFormat: "",
      });
      expect(select(max, { ...muxed, vbr: 900 }, reverse, false).selectedVideoFormat).toBe("muxed");
    }
  }
  expect(select(720, muxed).selectedVideoFormat).toBe("");
});
