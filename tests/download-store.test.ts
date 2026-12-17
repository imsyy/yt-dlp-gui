import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { createPinia, disposePinia, setActivePinia } from "pinia";
import { invoke } from "@tauri-apps/api/core";
import { useDownloadStore } from "@/stores/download";
import { normalizeTaskParams } from "@/utils/taskParams";
import type { DownloadTask } from "@/types";

const { handlers, mockState } = vi.hoisted(() => ({
  handlers: new Map<string, (event: { payload: Record<string, unknown> }) => void>(),
  mockState: {
    settings: { notifyMode: "none", showTaskbarProgress: false, maxConcurrent: 3 },
  },
}));
vi.mock("@tauri-apps/api/event", () => ({
  listen: vi.fn(async (event, handler) => {
    handlers.set(event, handler);
    return vi.fn();
  }),
}));
vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn(async () => []) }));
vi.mock("@tauri-apps/api/window", () => ({
  getCurrentWindow: () => ({ setProgressBar: vi.fn() }),
  ProgressBarStatus: { None: "none", Normal: "normal" },
}));
vi.mock("@tauri-apps/plugin-notification", () => ({
  isPermissionGranted: vi.fn(),
  requestPermission: vi.fn(),
  sendNotification: vi.fn(),
}));
vi.mock("@/locales", () => ({ default: { global: { t: (key: string) => key } } }));
vi.mock("@/stores/setting", () => ({
  useSettingStore: () => mockState.settings,
}));

let pinia: ReturnType<typeof createPinia>;
beforeEach(() => {
  pinia = createPinia();
  setActivePinia(pinia);
  mockState.settings = reactive({
    notifyMode: "none",
    showTaskbarProgress: false,
    maxConcurrent: 3,
  });
  handlers.clear();
  vi.clearAllMocks();
  vi.mocked(invoke).mockReset();
  vi.mocked(invoke).mockImplementation(async (command) =>
    command === "db_get_tasks" ? [] : undefined,
  );
});

afterEach(() => disposePinia(pinia));

const createTask = (id: string, status: DownloadTask["status"] = "queued"): DownloadTask => ({
  id,
  url: "https://example.com/video",
  title: "Video",
  thumbnail: "",
  formatLabel: "",
  status,
  percent: 0,
  speed: "",
  eta: "",
  downloaded: "",
  total: "",
  logs: [],
  createdAt: 0,
  params: normalizeTaskParams(),
});

const readyStore = async () => {
  const store = useDownloadStore();
  await vi.waitFor(() => {
    expect(store.loaded).toBe(true);
    expect(handlers.has("download-error")).toBe(true);
  });
  return store;
};

test.each(["clearFailed", "clearCancelled", "clearInterrupted"] as const)(
  "%s removes records without passing downloaded paths to file cleanup",
  async (clear) => {
    const store = await readyStore();
    const finished = "/downloads/earlier.mp4";
    const partial = "/downloads/interrupted.mp4";
    const status = clear === "clearCancelled" ? "cancelled" : "error";
    store.tasks.push(
      { ...createTask("earlier", "completed"), outputFile: finished },
      {
        ...createTask("interrupted", status),
        outputFile: partial,
        logs: [
          `[download] ${finished} has already been downloaded`,
          `[download] Destination: ${partial}`,
        ],
      },
    );
    vi.mocked(invoke).mockClear();

    await store[clear]();

    expect(store.tasks.map(({ id }) => id)).toEqual(["earlier"]);
    expect(vi.mocked(invoke).mock.calls).toEqual([["db_delete_tasks", { ids: ["interrupted"] }]]);
  },
);
