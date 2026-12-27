import { expect, test, vi } from "vitest";
import { createPinia, disposePinia } from "pinia";
import { createRenderer, getCurrentInstance, h, ssrContextKey } from "vue";
import { createMemoryHistory, createRouter } from "vue-router";
import Pending from "@/pages/Pending.vue";
import { usePendingStore } from "@/stores/pending";
import type { FetchedVideoData, PendingItem, VideoFormat } from "@/types";

vi.mock("vue-i18n", () => ({ useI18n: () => ({ t: (key: string) => key }) }));
vi.mock("@/locales", () => ({
  default: { global: { t: (key: string) => key } },
  resolveLocale: () => "en-US",
  setI18nLocale: vi.fn(),
}));
vi.mock("@/stores/video", () => ({
  useVideoStore: () => ({ fetching: false, fetchVideoInfo: vi.fn() }),
}));
vi.mock("@/composables/useDownloadLauncher", () => ({
  useDownloadLauncher: () => ({ launchDownload: vi.fn() }),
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

const mib = 1024 * 1024;
const format = (id: string, video: boolean, bytes: number | null): VideoFormat => ({
  format_id: id,
  ext: video ? "mp4" : "webm",
  resolution: "",
  height: video ? 1080 : null,
  width: null,
  fps: null,
  vcodec: video ? "h264" : "none",
  acodec: video ? "none" : "opus",
  filesize: bytes,
  filesize_approx: null,
  format_note: "",
  tbr: null,
  abr: null,
});
const video = format("video", true, 2 * mib);
const audio = format("audio", false, mib);
const otherAudio = format("other", false, mib);
const unknownAudio = { ...audio, filesize: null };
const approxAudio = { ...audio, filesize: null, filesize_approx: mib };

const data: FetchedVideoData = {
  url: "https://example.com/synthetic",
  videoInfo: {
    title: "Synthetic fixture",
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
  videoFormats: [video],
  audioFormats: [audio],
  isPlaylist: false,
  playlistEntries: [],
};

// Exercise the actual Pending component's displayed size computed property.
// Like the existing mounted-component tests, no DOM or Tauri/media I/O is needed.
const mountPending = async (overrides: Partial<PendingItem>) => {
  const pinia = createPinia();
  const pending = usePendingStore(pinia);
  pending.add(data);
  Object.assign(pending.activeItem!, {
    downloadMode: "default",
    selectedVideoFormat: "video",
    selectedAudioFormat: "audio",
    ...overrides,
  });

  let state!: { estimatedSizeText: string };
  const Page = {
    ...Pending,
    render: () => {
      state = (getCurrentInstance() as unknown as { setupState: typeof state }).setupState;
      return null;
    },
  };
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/", component: { render: () => null } }],
  });
  const app = renderer.createApp({ render: () => h(Page) });
  app.use(pinia);
  app.use(router);
  app.provide(ssrContextKey, { modules: new Set() });
  await router.push("/");
  await router.isReady();
  app.mount({});
  return {
    state,
    item: pending.activeItem!,
    unmount: () => {
      app.unmount();
      disposePinia(pinia);
    },
  };
};

const cases: Array<[string, Partial<PendingItem>, string]> = [
  ["exact selected streams", {}, "3.0 MB"],
  ["custom format override", { customArgs: "-f bestaudio" }, "common.unknown"],
  ["whitespace-only custom arguments", { customArgs: "  " }, "3.0 MB"],
  ["approximate audio", { audioFormats: [approxAudio] }, "~3.0 MB"],
  [
    "approximate video",
    { videoFormats: [{ ...video, filesize: null, filesize_approx: 2 * mib }] },
    "~3.0 MB",
  ],
  ["missing audio size", { audioFormats: [unknownAudio] }, "common.unknown"],
  ["missing video size", { videoFormats: [{ ...video, filesize: null }] }, "common.unknown"],
  ["unavailable selected format", { selectedAudioFormat: "missing" }, "common.unknown"],
  [
    "multiple audio tracks",
    { audioFormats: [audio, otherAudio], selectedAudioFormat: "audio+other" },
    "4.0 MB",
  ],
  [
    "multiple audio tracks with one unknown",
    {
      audioFormats: [audio, { ...otherAudio, filesize: null }],
      selectedAudioFormat: "audio+other",
    },
    "common.unknown",
  ],
  ["audio mode", { downloadMode: "audio" }, "1.0 MB"],
  [
    "audio mode with automatic track",
    { downloadMode: "audio", selectedAudioFormat: "" },
    "common.unknown",
  ],
  ["extract audio", { extractAudio: true }, "1.0 MB"],
  ["audio-only recode", { recodeFormat: "m4a" }, "1.0 MB"],
  ["video mode ignores audio", { downloadMode: "video", audioFormats: [unknownAudio] }, "2.0 MB"],
  [
    "combined source without another selected audio track",
    { videoFormats: [{ ...video, acodec: "aac" }], selectedAudioFormat: "" },
    "2.0 MB",
  ],
  ["implicit companion audio", { selectedAudioFormat: "" }, "common.unknown"],
  ["no merge, explicit video only", { selectedAudioFormat: "", noMerge: true }, "2.0 MB"],
  ["playlist", { isPlaylist: true }, "common.unknown"],
  ["section", { startTime: 5000, endTime: 10000 }, "common.unknown"],
  ["live stream", { videoInfo: { ...data.videoInfo, is_live: true } }, "common.unknown"],
  ["zero start and no end is not a section", { startTime: 0 }, "3.0 MB"],
  ["no selected streams", { selectedVideoFormat: "", selectedAudioFormat: "" }, "common.unknown"],
];

test.each(cases)("Pending size: %s", async (_name, overrides, expected) => {
  const mounted = await mountPending(overrides);
  try {
    expect(mounted.state.estimatedSizeText).toBe(expected);
  } finally {
    mounted.unmount();
  }
});

test("Pending size updates when the selected format metadata changes", async () => {
  const mounted = await mountPending({});
  try {
    expect(mounted.state.estimatedSizeText).toBe("3.0 MB");
    mounted.item.audioFormats = [approxAudio];
    expect(mounted.state.estimatedSizeText).toBe("~3.0 MB");
    mounted.item.audioFormats = [unknownAudio];
    expect(mounted.state.estimatedSizeText).toBe("common.unknown");
  } finally {
    mounted.unmount();
  }
});
