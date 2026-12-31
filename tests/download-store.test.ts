import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { createPinia, disposePinia, setActivePinia } from "pinia";
import { invoke } from "@tauri-apps/api/core";
import { useDownloadStore } from "@/stores/download";
import { normalizeTaskParams } from "@/utils/taskParams";
import { MAX_TASK_LOGS } from "@/utils/logs";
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

const deferred = <T = void>() => {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((accept, fail) => {
    resolve = accept;
    reject = fail;
  });
  return { promise, resolve, reject };
};

const readyStore = async () => {
  const store = useDownloadStore();
  await vi.waitFor(() => {
    expect(store.loaded).toBe(true);
    expect(handlers.has("download-error")).toBe(true);
  });
  return store;
};

const starts = () =>
  vi.mocked(invoke).mock.calls.filter(([command]) => command === "start_download");

const complete = (id: string) =>
  handlers.get("download-complete")!({ payload: { id, outputFile: `${id}.mp4` } });

test("completed downloads retain and persist their bounded diagnostic logs", async () => {
  const store = useDownloadStore();
  await vi.waitFor(() => expect(handlers.has("download-complete")).toBe(true));
  store.tasks.push({
    id: "test",
    url: "https://example.com/video",
    title: "Video",
    thumbnail: "",
    formatLabel: "",
    status: "downloading",
    percent: 0,
    speed: "",
    eta: "",
    downloaded: "",
    total: "",
    logs: [],
    createdAt: 0,
    params: normalizeTaskParams(),
  });
  for (let index = 0; index < 600; index += 1) {
    handlers.get("download-log")!({ payload: { id: "test", line: `line ${index}` } });
  }
  handlers.get("download-complete")!({ payload: { id: "test", outputFile: "video.mp4" } });
  const task = store.tasks[0];
  expect(task.status).toBe("completed");
  expect(task.logs).toHaveLength(MAX_TASK_LOGS);
  expect(task.logs[task.logs.length - 1]).toBe("line 599");
  expect(invoke).toHaveBeenCalledWith("db_upsert_task", { task });
});

test("restored queues fill every available slot and resume after a completion", async () => {
  mockState.settings.maxConcurrent = 2;
  vi.mocked(invoke).mockImplementation(async (command) =>
    command === "db_get_tasks"
      ? [createTask("first"), createTask("second"), createTask("third")]
      : undefined,
  );
  const store = await readyStore();
  await vi.waitFor(() => expect(starts()).toHaveLength(2));
  expect(store.activeCount).toBe(2);
  expect(store.tasks.find((task) => task.id === "third")?.status).toBe("queued");

  complete("first");
  await vi.waitFor(() => expect(starts()).toHaveLength(3));
  expect(store.activeCount).toBe(2);
});

test("a failed start keeps its diagnostics and does not stall the remaining queue", async () => {
  mockState.settings.maxConcurrent = 2;
  vi.mocked(invoke).mockImplementation(async (command, args) => {
    if (command === "db_get_tasks") {
      return [createTask("broken"), createTask("second"), createTask("third")];
    }
    if (
      command === "start_download" &&
      (args as { params: { id: string } }).params.id === "broken"
    ) {
      throw new Error("cannot spawn yt-dlp");
    }
  });
  const store = await readyStore();
  await vi.waitFor(() => expect(starts()).toHaveLength(3));
  expect(store.tasks[0]).toMatchObject({ status: "error", error: "cannot spawn yt-dlp" });
  expect(store.activeCount).toBe(2);
  expect(invoke).toHaveBeenCalledWith(
    "db_upsert_task",
    expect.objectContaining({ task: expect.objectContaining({ id: "broken", status: "error" }) }),
  );
});

test("concurrent submissions start once each without exceeding the configured limit", async () => {
  mockState.settings.maxConcurrent = 2;
  const store = await readyStore();
  await Promise.all([
    store.addTask(createTask("one")),
    store.addTask(createTask("two")),
    store.addTask(createTask("three")),
  ]);
  expect(starts()).toHaveLength(2);
  expect(
    new Set(starts().map(([, args]) => (args as { params: { id: string } }).params.id)).size,
  ).toBe(2);
  expect(store.activeCount).toBe(2);
  expect(store.tasks.filter((task) => task.status === "queued")).toHaveLength(1);

  mockState.settings.maxConcurrent = 3;
  await vi.waitFor(() => expect(starts()).toHaveLength(3));
  expect(store.activeCount).toBe(3);
});

test("an unpersisted task cannot be picked up by another scheduling trigger", async () => {
  const store = await readyStore();
  const writing = deferred();
  vi.mocked(invoke).mockImplementation(async (command) => {
    if (command === "db_upsert_task") await writing.promise;
  });
  const adding = store.addTask(createTask("pending"));
  await vi.waitFor(() => expect(store.tasks).toHaveLength(1));
  mockState.settings.maxConcurrent = 4;
  await nextTick();
  expect(starts()).toHaveLength(0);

  writing.resolve();
  expect(await adding).toBe("started");
  expect(starts()).toHaveLength(1);
});

test("a database failure prevents the task from starting", async () => {
  const store = await readyStore();
  const error = vi.spyOn(console, "error").mockImplementation(() => {});
  vi.mocked(invoke).mockRejectedValue(new Error("database unavailable"));
  expect(await store.addTask(createTask("unsaved"))).toBe("failed");
  expect(store.tasks[0].status).toBe("error");
  expect(starts()).toHaveLength(0);
  error.mockRestore();
});

test("cancelling during startup waits for the process and keeps its slot reserved", async () => {
  mockState.settings.maxConcurrent = 1;
  const store = await readyStore();
  const starting = deferred();
  const cancelling = deferred();
  vi.mocked(invoke).mockImplementation(async (command) => {
    if (command === "start_download" && starts().length === 1) await starting.promise;
    if (command === "cancel_download") await cancelling.promise;
  });
  const addingFirst = store.addTask(createTask("first"));
  await vi.waitFor(() => expect(starts()).toHaveLength(1));
  const cancelled = store.cancelTask("first");
  const addingSecond = store.addTask(createTask("second"));
  expect(invoke).not.toHaveBeenCalledWith("cancel_download", expect.anything());
  expect(store.activeCount).toBe(1);
  complete("first");
  expect(store.tasks.find((task) => task.id === "first")?.status).toBe("cancelled");

  starting.resolve();
  await vi.waitFor(() =>
    expect(invoke).toHaveBeenCalledWith("cancel_download", { id: "first", deleteFiles: false }),
  );
  expect(starts()).toHaveLength(1);
  expect(store.activeCount).toBe(1);
  cancelling.resolve();
  await cancelled;
  await Promise.all([addingFirst, addingSecond]);
  await vi.waitFor(() => expect(starts()).toHaveLength(2));
  expect(store.tasks.find((task) => task.id === "first")?.status).toBe("cancelled");
});

test("a startup rejection cannot turn a cancelled task back into an error", async () => {
  const store = await readyStore();
  const starting = deferred();
  vi.mocked(invoke).mockImplementation(async (command) => {
    if (command === "start_download") await starting.promise;
  });
  const adding = store.addTask(createTask("first"));
  await vi.waitFor(() => expect(starts()).toHaveLength(1));
  const cancelled = store.cancelTask("first");
  starting.reject(new Error("FFmpeg unavailable"));
  await Promise.all([adding, cancelled]);
  expect(store.tasks[0].status).toBe("cancelled");
  expect(store.tasks[0].error).toBeUndefined();
});

test("retries are deduplicated and cancellation during their persistence prevents startup", async () => {
  const store = await readyStore();
  store.tasks.push(createTask("failed", "error"));
  const saving = deferred();
  vi.mocked(invoke).mockImplementation(async (command) => {
    if (command === "db_replace_task") await saving.promise;
  });
  const retrying = store.retryTask("failed");
  const cancelling = store.cancelTask("failed");
  expect(await store.retryTask("failed")).toBe(false);
  expect(store.tasks[0].id).toBe("failed");
  expect(
    vi.mocked(invoke).mock.calls.filter(([command]) => command === "db_replace_task"),
  ).toHaveLength(1);
  saving.resolve();
  await Promise.all([retrying, cancelling]);
  expect(store.tasks).toHaveLength(1);
  expect(store.tasks[0].status).toBe("cancelled");
  expect(starts()).toHaveLength(0);
});

test("clearing a failed task during retry deletes the committed replacement without starting it", async () => {
  const store = await readyStore();
  store.tasks.push({ ...createTask("failed", "error"), outputFile: "/downloads/video.mp4" });
  const saving = deferred();
  vi.mocked(invoke).mockImplementation(async (command) => {
    if (command === "db_replace_task") await saving.promise;
  });
  const retrying = store.retryTask("failed");
  const clearing = store.clearFailed();
  expect(invoke).not.toHaveBeenCalledWith("db_delete_tasks", expect.anything());
  saving.resolve();
  await Promise.all([retrying, clearing]);
  const payload = vi
    .mocked(invoke)
    .mock.calls.find(([command]) => command === "db_replace_task")?.[1];
  const newId = (payload as { task: DownloadTask }).task.id;
  expect(invoke).toHaveBeenCalledWith("db_delete_tasks", { ids: [newId] });
  expect(store.tasks).toHaveLength(0);
  expect(starts()).toHaveLength(0);
});

test("preparing replacements are kept out of the queue until their new row is saved", async () => {
  const store = await readyStore();
  await store.addTask(createTask("prepare_first", "preparing"));
  const saving = deferred();
  vi.mocked(invoke).mockImplementation(async (command) => {
    if (command === "db_replace_task") await saving.promise;
  });
  const replacing = store.addTask(createTask("ready"), "prepare_first");
  await vi.waitFor(() =>
    expect(invoke).toHaveBeenCalledWith("db_replace_task", {
      oldId: "prepare_first",
      expectedStatus: "preparing",
      task: expect.objectContaining({ id: "ready", status: "queued" }),
    }),
  );
  expect(store.tasks[0].id).toBe("prepare_first");
  mockState.settings.maxConcurrent = 4;
  await nextTick();
  expect(starts()).toHaveLength(0);
  saving.resolve();
  expect(await replacing).toBe("started");
  expect(store.tasks).toHaveLength(1);
  expect(store.tasks[0].id).toBe("ready");
  expect(starts()).toHaveLength(1);
});

test("failed preparation replacement retains the durable recovery record", async () => {
  const store = await readyStore();
  const original = createTask("prepare_first", "preparing");
  await store.addTask(original);
  const persisted = new Map([[original.id, structuredClone(original)]]);
  vi.mocked(invoke).mockImplementation(async (command, args) => {
    if (command === "db_delete_task") {
      persisted.delete((args as { id: string }).id);
    }
    if (command === "db_replace_task" || command === "db_upsert_task") {
      throw new Error("disk full");
    }
    if (command === "db_get_tasks") {
      // The backend marks interrupted preparing and queued tasks as error at startup.
      return [...persisted.values()].map((task) => ({ ...task, status: "error" }));
    }
  });
  const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
  try {
    expect(await store.addTask(createTask("ready"), original.id)).toBe("failed");
    expect(store.tasks[0]).toMatchObject({ id: original.id, status: "error" });
    expect(starts()).toHaveLength(0);
    await store.loadTasks();
    expect(store.tasks.map(({ id }) => id)).toEqual([original.id]);
  } finally {
    consoleError.mockRestore();
  }
});

test("removing preparation during replacement waits for the transaction and never starts it", async () => {
  const store = await readyStore();
  await store.addTask(createTask("prepare_first", "preparing"));
  const saving = deferred();
  vi.mocked(invoke).mockImplementation(async (command) => {
    if (command === "db_replace_task") await saving.promise;
  });
  const replacing = store.addTask(createTask("ready"), "prepare_first");
  await vi.waitFor(() => expect(invoke).toHaveBeenCalledWith("db_replace_task", expect.anything()));
  const removing = store.removeTask("prepare_first");
  expect(await store.addTask(createTask("duplicate"), "prepare_first")).toBe("failed");
  saving.resolve();
  expect(await replacing).toBe("failed");
  await removing;
  expect(store.tasks).toHaveLength(0);
  expect(starts()).toHaveLength(0);
  expect(invoke).toHaveBeenCalledWith("db_delete_task", { id: "ready" });
});

test("removing a task waits for older writes and cannot recreate an orphaned row", async () => {
  const store = await readyStore();
  const writing = deferred();
  let saved = false;
  vi.mocked(invoke).mockImplementation(async (command) => {
    if (command === "db_upsert_task" && !saved) {
      await writing.promise;
      saved = true;
    }
    if (command === "db_delete_task") expect(saved).toBe(true);
  });
  const adding = store.addTask(createTask("remove"));
  await vi.waitFor(() => expect(store.tasks).toHaveLength(1));
  const removing = store.removeTask("remove");
  writing.resolve();
  await Promise.all([adding, removing]);
  expect(store.tasks).toHaveLength(0);
  expect(starts()).toHaveLength(0);
  expect(invoke).toHaveBeenLastCalledWith("db_delete_task", { id: "remove" });
});

test("completed history survives an unavailable output drive and reconnect until explicitly removed", async () => {
  const externalFile = "/external-drive/archive.mp4";
  const internalFile = "/downloads/video.mp4";
  let persisted = [
    { ...createTask("archive", "completed"), outputFile: externalFile },
    { ...createTask("video", "completed"), outputFile: internalFile },
  ];
  let connected = false;
  vi.mocked(invoke).mockImplementation(async (command, args) => {
    if (command === "db_get_tasks") return structuredClone(persisted);
    if (command === "check_files_exist") {
      const { paths } = args as { paths: string[] };
      return paths.map((path) => path !== externalFile || connected);
    }
    if (command === "db_delete_tasks") {
      const { ids } = args as { ids: string[] };
      persisted = persisted.filter((task) => !ids.includes(task.id));
    }
    if (command === "db_delete_task") {
      const { id } = args as { id: string };
      persisted = persisted.filter((task) => task.id !== id);
    }
  });

  const ids = ["archive", "video"];
  const store = await readyStore();
  expect(store.tasks.map(({ id }) => id)).toEqual(ids);
  expect(store.tasks.every(({ status }) => status === "completed")).toBe(true);
  expect(persisted.map(({ id }) => id)).toEqual(ids);

  connected = true;
  await store.loadTasks();
  expect(store.tasks.map(({ id }) => id)).toEqual(ids);
  expect(persisted.map(({ id }) => id)).toEqual(ids);
  // Loading history must neither probe potentially slow drives nor mutate persisted records.
  expect(invoke).not.toHaveBeenCalledWith("check_files_exist", expect.anything());
  expect(invoke).not.toHaveBeenCalledWith("db_delete_tasks", expect.anything());
  expect(invoke).not.toHaveBeenCalledWith("db_delete_task", expect.anything());

  await store.removeTask("archive");
  expect(store.tasks.map(({ id }) => id)).toEqual(["video"]);
  expect(persisted.map(({ id }) => id)).toEqual(["video"]);
  expect(invoke).toHaveBeenCalledWith("db_delete_task", { id: "archive" });
  expect(invoke).not.toHaveBeenCalledWith("delete_task_output_file", expect.anything());
});

test("refused output deletion keeps the task and record-only removal never deletes the file", async () => {
  const store = await readyStore();
  store.tasks.push(
    { ...createTask("first", "completed"), outputFile: "video.mp4" },
    { ...createTask("second", "completed"), outputFile: "video.mp4" },
  );
  vi.mocked(invoke).mockImplementation(async (command) => {
    if (command === "delete_task_output_file") throw "err_shared_output_file";
  });
  await expect(store.removeTask("second", true)).rejects.toBe("err_shared_output_file");
  expect(store.tasks.map(({ id }) => id)).toEqual(["first", "second"]);
  expect(invoke).toHaveBeenCalledWith("delete_task_output_file", { id: "second" });
  expect(invoke).not.toHaveBeenCalledWith("db_delete_task", expect.anything());

  vi.mocked(invoke).mockClear();
  await store.removeTask("second");
  expect(store.tasks.map(({ id }) => id)).toEqual(["first"]);
  expect(invoke).not.toHaveBeenCalledWith("delete_task_output_file", expect.anything());
  expect(invoke).toHaveBeenLastCalledWith("db_delete_task", { id: "second" });

  vi.mocked(invoke).mockResolvedValue(undefined);
  await store.removeTask("first", true);
  expect(invoke).toHaveBeenCalledWith("delete_task_output_file", { id: "first" });
  expect(invoke).toHaveBeenLastCalledWith("db_delete_task", { id: "first" });
  expect(store.tasks).toHaveLength(0);
});

test("re-downloading preserves completed history and sends its clone through the queue", async () => {
  const store = await readyStore();
  store.tasks.push(createTask("history", "completed"));
  await store.reDownloadTask("history");
  expect(store.tasks).toHaveLength(2);
  expect(store.tasks.find((task) => task.id === "history")?.status).toBe("completed");
  expect(store.tasks[0].status).toBe("downloading");
  expect(starts()).toHaveLength(1);
});

test("clearing cancelled tasks waits for in-flight startup and cannot recreate their rows", async () => {
  const store = await readyStore();
  const starting = deferred();
  vi.mocked(invoke).mockImplementation(async (command) => {
    if (command === "start_download") await starting.promise;
  });
  const adding = store.addTask(createTask("clear"));
  await vi.waitFor(() => expect(starts()).toHaveLength(1));
  const cancelling = store.cancelTask("clear");
  const clearing = store.clearCancelled();
  expect(store.tasks).toHaveLength(0);
  expect(invoke).not.toHaveBeenCalledWith("db_delete_tasks", expect.anything());
  starting.resolve();
  await Promise.all([adding, cancelling, clearing]);
  expect(invoke).toHaveBeenLastCalledWith("db_delete_tasks", { ids: ["clear"] });
});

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

test("clearing completed history waits for the final state to be persisted", async () => {
  const store = await readyStore();
  store.tasks.push(createTask("done", "downloading"));
  const writing = deferred();
  vi.mocked(invoke).mockImplementation(async (command) => {
    if (command === "db_upsert_task") await writing.promise;
  });
  complete("done");
  const clearing = store.clearCompleted();
  expect(store.tasks).toHaveLength(0);
  expect(invoke).not.toHaveBeenCalledWith("db_delete_tasks", expect.anything());
  writing.resolve();
  await clearing;
  expect(invoke).toHaveBeenLastCalledWith("db_delete_tasks", { ids: ["done"] });
});

test("edited retries persist the complete task configuration before starting", async () => {
  const store = await readyStore();
  const original = createTask("edit", "error");
  original.params = normalizeTaskParams({
    downloadDir: "D:/original",
    cookieFile: "D:/cookies.txt",
    cookieBrowser: "firefox",
    proxy: "http://old-proxy:8080",
    subtitles: ["sub:en", "auto:zh"],
    playlistItems: "2,5",
    noPlaylist: false,
    noOverwrites: true,
    embedMetadata: true,
  });
  store.tasks.push(original);
  const edited = {
    ...original.params,
    subtitles: [...original.params.subtitles],
    downloadMode: "audio",
    downloadDir: "D:/fixed",
    outputTemplate: "literal%% %(title)s.%(ext)s",
    startTime: 90000,
    endTime: 90100,
    ffmpegArgs: "-threads 2",
    customArgs: "--sleep-requests 2",
    noMerge: true,
  };
  const saving = deferred();
  vi.mocked(invoke).mockImplementation(async (command) => {
    if (command === "db_replace_task") await saving.promise;
  });
  const retrying = store.retryTask("edit", edited);
  await vi.waitFor(() =>
    expect(invoke).toHaveBeenCalledWith("db_replace_task", {
      oldId: "edit",
      task: expect.objectContaining({ params: edited }),
    }),
  );
  expect(starts()).toHaveLength(0);
  edited.subtitles.push("sub:fr");
  edited.downloadDir = "D:/changed-after-submit";
  edited.ffmpegArgs = "";
  edited.customArgs = "";
  saving.resolve();
  expect(await retrying).toBe(true);
  expect(store.tasks[0].formatLabel).toBe("detail.audioOnly");
  expect(invoke).toHaveBeenCalledWith("start_download", {
    params: expect.objectContaining({
      downloadDir: "D:/fixed",
      outputTemplate: "literal%% %(title)s.%(ext)s",
      cookieFile: "D:/cookies.txt",
      cookieBrowser: "firefox",
      proxy: "http://old-proxy:8080",
      subtitles: ["sub:en", "auto:zh"],
      playlistItems: "2,5",
      noPlaylist: false,
      noOverwrites: true,
      embedMetadata: true,
      startTime: 90000,
      endTime: 90100,
      ffmpegArgs: "-threads 2",
      customArgs: "--sleep-requests 2",
    }),
  });
});

test("failed retry persistence leaves the original task and diagnostics intact", async () => {
  const store = await readyStore();
  const original = {
    ...createTask("failed", "error"),
    error: "original error",
    logs: ["original diagnostic"],
  };
  store.tasks.push(original);
  vi.mocked(invoke).mockImplementation(async (command) => {
    if (command === "db_replace_task" || command === "db_upsert_task") {
      throw new Error("disk full");
    }
  });
  const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
  try {
    expect(await store.retryTask(original.id)).toBe(false);
    expect(store.tasks).toEqual([
      expect.objectContaining({
        id: "failed",
        status: "error",
        error: "original error",
        logs: ["original diagnostic"],
      }),
    ]);
    expect(invoke).not.toHaveBeenCalledWith("db_delete_task", expect.anything());
    expect(starts()).toHaveLength(0);
  } finally {
    consoleError.mockRestore();
  }
});

test("edited retries cannot replace parameters of an active task", async () => {
  const store = await readyStore();
  store.tasks.push(createTask("active", "downloading"));
  const originalParams = { ...store.tasks[0].params };
  expect(await store.retryTask("active", normalizeTaskParams({ downloadMode: "audio" }))).toBe(
    false,
  );
  expect(store.tasks[0].params).toEqual(originalParams);
  expect(starts()).toHaveLength(0);
  expect(invoke).not.toHaveBeenCalledWith("db_delete_task", expect.anything());
});

test("preparation placeholders cannot be retried as resolved downloads", async () => {
  const store = await readyStore();
  const preparation = createTask("prepare_failed", "error");
  const ordinary = createTask("dl_failed", "error");
  ordinary.params = normalizeTaskParams({
    url: ordinary.url,
    videoFormat: "18",
    embedChapters: true,
  });
  store.tasks.push(preparation, ordinary);
  expect(await store.retryTask(preparation.id)).toBe(false);
  expect(await store.retryTask(preparation.id, normalizeTaskParams(preparation.params))).toBe(
    false,
  );
  await store.retryAllInterrupted();
  expect(store.tasks.find((task) => task.id === preparation.id)?.status).toBe("error");
  expect(starts()).toHaveLength(1);
  expect(starts()[0][1]).toMatchObject({ params: { videoFormat: "18", embedChapters: true } });
});
