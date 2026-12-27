import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { createPinia, disposePinia } from "pinia";
import persistedState from "pinia-plugin-persistedstate";
import { createRenderer, ssrContextKey } from "vue";
import { invoke } from "@tauri-apps/api/core";
import ToolManager from "@/components/ToolManager.vue";
import { useSettingStore } from "@/stores/setting";
import { useStatusStore } from "@/stores/status";
import type { ToolStatus, ToolUpdateCheck, YtdlpChannel } from "@/types";

vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn() }));
vi.mock("@tauri-apps/api/event", () => ({ listen: vi.fn(async () => () => {}) }));
vi.mock("@tauri-apps/plugin-dialog", () => ({ open: vi.fn() }));
vi.mock("@tauri-apps/plugin-clipboard-manager", () => ({ writeText: vi.fn() }));
vi.mock("vue-i18n", () => ({ useI18n: () => ({ t: (key: string) => key }) }));
vi.mock("@/locales", () => ({ resolveLocale: () => "en-US", setI18nLocale: vi.fn() }));
vi.mock("@/utils/format", () => ({ formatError: (error: string) => error }));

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

interface Tool {
  key: "yt-dlp";
  title: string;
  installCommand: string;
  updateCommand: string;
}

interface ManagerState {
  localPathInput: string;
  statuses: Record<string, ToolStatus | null>;
  tools: Tool[];
  getSourceOptions: (tool: string) => { value: string }[];
  handleSourceChange: (tool: Tool, value: "managed" | "system" | "local") => Promise<void>;
  handleCheckUpdate: (tool: Tool) => Promise<void>;
  handleChannelChange: (value: YtdlpChannel) => Promise<void>;
  handleLocalPathApply: () => Promise<void>;
  handleInstall: (tool: Tool) => Promise<void>;
  handleUpdate: (tool: Tool) => Promise<void> | undefined;
  hasToolUpdate: (tool: string) => boolean;
}

const storage = new Map<string, string>();
const activeManagers: (() => void)[] = [];
let backendConfig = { ytdlp: "local", ytdlpLocalPath: "" };
const workingStatus = (path: string, source: ToolStatus["source"] = "local"): ToolStatus => ({
  installed: true,
  runnable: true,
  version: "2026.10.22",
  path,
  source,
  isManaged: source === "managed",
  canUpdate: source === "managed" || source === "system",
  error: null,
});

const settle = async () => {
  for (let i = 0; i < 12; i++) await Promise.resolve();
  await nextTick();
};

const mountManager = async (source: "local" | "managed" | "system" = "local") => {
  const pinia = createPinia().use(persistedState);
  let state: ManagerState;
  const Component = {
    ...ToolManager,
    render: () => {
      state = (getCurrentInstance() as unknown as { setupState: ManagerState }).setupState;
      return null;
    },
  };
  const app = renderer.createApp({ render: () => h(Component) });
  app.use(pinia);
  app.provide(ssrContextKey, { modules: new Set() });
  const settings = useSettingStore(pinia);
  settings.ytdlpSource = source;
  app.mount({});
  activeManagers.push(() => {
    app.unmount();
    disposePinia(pinia);
  });
  await settle();
  return { state: state!, settings, status: useStatusStore(pinia) };
};

beforeEach(() => {
  storage.clear();
  backendConfig = { ytdlp: "local", ytdlpLocalPath: "" };
  const localStorage = {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
  };
  vi.stubGlobal("localStorage", localStorage);
  vi.stubGlobal("window", {
    localStorage,
    $message: { error: vi.fn(), success: vi.fn() },
    $dialog: { warning: vi.fn() },
  });
  vi.mocked(invoke).mockReset();
  vi.mocked(invoke).mockImplementation(async (command, args) => {
    if (command === "set_tool_sources") {
      backendConfig = args as typeof backendConfig;
    } else if (command === "get_ytdlp_status") {
      if (backendConfig.ytdlp !== "local") {
        return workingStatus(
          `${backendConfig.ytdlp}-tool`,
          backendConfig.ytdlp as ToolStatus["source"],
        );
      }
      return backendConfig.ytdlpLocalPath
        ? workingStatus(backendConfig.ytdlpLocalPath)
        : {
            ...workingStatus(""),
            installed: false,
            runnable: false,
            error: "err_ytdlp_local_path_empty",
          };
    } else if (command.startsWith("get_")) {
      return workingStatus("system-tool", "system");
    }
  });
});

afterEach(() => {
  activeManagers.splice(0).forEach((unmount) => unmount());
  vi.unstubAllGlobals();
});

test("saves the exact local path and keeps an empty saved path visibly invalid", async () => {
  const manager = await mountManager();
  expect(manager.state.getSourceOptions("yt-dlp").map((option) => option.value)).toContain("local");
  expect(manager.state.getSourceOptions("deno").map((option) => option.value)).not.toContain(
    "local",
  );
  const path = " C:\\下载文件\\my venv\\Scripts\\yt-dlp.exe ";
  manager.state.localPathInput = path;
  await manager.state.handleLocalPathApply();
  await nextTick();
  expect(manager.settings.ytdlpLocalPath).toBe(path);
  expect(backendConfig.ytdlpLocalPath).toBe(path);
  expect(JSON.parse(storage.get("setting")!).ytdlpLocalPath).toBe(path);

  manager.state.localPathInput = "";
  await manager.state.handleLocalPathApply();
  expect(manager.settings.ytdlpSource).toBe("local");
  expect(manager.settings.ytdlpLocalPath).toBe("");
  expect(manager.state.localPathInput).toBe("");
  expect(manager.state.statuses["yt-dlp"]?.runnable).toBe(false);
  expect(manager.state.statuses["yt-dlp"]?.error).toBe("err_ytdlp_local_path_empty");
  expect(backendConfig.ytdlp).toBe("local");
});

test("local and CLI installations cannot trigger download or update operations", async () => {
  const manager = await mountManager();
  const tool = manager.state.tools[0];
  await manager.state.handleInstall(tool);
  await manager.state.handleUpdate(tool);
  manager.status.toolUpdates["yt-dlp"] = {
    updateAvailable: true,
    nativeArchitectureUpgrade: false,
    currentVersion: "old",
    latestVersion: "new",
  };
  expect(manager.state.hasToolUpdate("yt-dlp")).toBe(false);

  manager.state.statuses["yt-dlp"] = workingStatus("CLI-path", "custom");
  manager.settings.ytdlpSource = "managed";
  await manager.state.handleInstall(tool);
  await manager.state.handleUpdate(tool);
  manager.state.localPathInput = "unapplied-edit";
  await manager.state.handleLocalPathApply();
  expect(manager.settings.ytdlpLocalPath).toBe("");
  expect(invoke).not.toHaveBeenCalledWith("download_ytdlp");
  expect(invoke).not.toHaveBeenCalledWith("update_ytdlp");
});

test("an old executable probe cannot replace the status of a newly saved path", async () => {
  let finishOldProbe: (status: ToolStatus) => void = () => {};
  const invokeNormally = vi.mocked(invoke).getMockImplementation()!;
  let first = true;
  vi.mocked(invoke).mockImplementation((command, args) => {
    if (command === "get_ytdlp_status" && first) {
      first = false;
      return new Promise((resolve) => {
        finishOldProbe = resolve;
      });
    }
    return invokeNormally(command, args);
  });
  const manager = await mountManager();
  manager.state.localPathInput = "C:\\new venv\\Scripts\\yt-dlp.exe";
  await manager.state.handleLocalPathApply();
  finishOldProbe(workingStatus("old-managed-path", "managed"));
  await settle();
  expect(manager.state.statuses["yt-dlp"]?.path).toBe("C:\\new venv\\Scripts\\yt-dlp.exe");
  expect(manager.state.statuses["yt-dlp"]?.source).toBe("local");
});

const nativeReplacement: ToolUpdateCheck = {
  updateAvailable: true,
  nativeArchitectureUpgrade: true,
  currentVersion: "2026.10.22",
  latestVersion: "2026.10.22",
};

const systemUpdate: ToolUpdateCheck = {
  updateAvailable: true,
  nativeArchitectureUpgrade: false,
  currentVersion: "2026.10.22",
  latestVersion: "2026.12.12",
};

const deferredCheck = (next = systemUpdate) => {
  const invokeNormally = vi.mocked(invoke).getMockImplementation()!;
  let finish: (result: ToolUpdateCheck) => void = () => {};
  let first = true;
  vi.mocked(invoke).mockImplementation((command, args) => {
    if (command === "check_tool_update") {
      if (first) {
        first = false;
        return new Promise((resolve) => {
          finish = resolve;
        });
      }
      return Promise.resolve(next);
    }
    return invokeNormally(command, args);
  });
  return (result: ToolUpdateCheck) => finish(result);
};

test("a delayed managed check does not show a replacement dialog or update the System executable", async () => {
  const manager = await mountManager("managed");
  const tool = manager.state.tools[0];
  const finish = deferredCheck();
  const pending = manager.state.handleCheckUpdate(tool);
  await settle();
  await manager.state.handleSourceChange(tool, "system");
  finish(nativeReplacement);
  await pending;
  expect(manager.status.toolUpdates["yt-dlp"]).toBeNull();
  expect(window.$dialog.warning).not.toHaveBeenCalled();

  // An ordinary System check/confirmation still works.
  await manager.state.handleCheckUpdate(tool);
  const dialog = vi.mocked(window.$dialog.warning).mock.calls[0][0];
  expect(dialog?.content).toBe("settings.toolUpdateConfirm");
  dialog?.onPositiveClick?.({} as MouseEvent);
  await settle();
  expect(invoke).toHaveBeenCalledWith("update_ytdlp", {
    expectedSource: "system",
    expectedChannel: "stable",
  });
});

test("a replacement confirmation cannot survive a source round-trip, but a fresh one can update", async () => {
  const manager = await mountManager("managed");
  const tool = manager.state.tools[0];
  const invokeNormally = vi.mocked(invoke).getMockImplementation()!;
  vi.mocked(invoke).mockImplementation((command, args) =>
    command === "check_tool_update"
      ? Promise.resolve(nativeReplacement)
      : invokeNormally(command, args),
  );
  await manager.state.handleCheckUpdate(tool);
  const staleDialog = vi.mocked(window.$dialog.warning).mock.calls[0][0];
  // Dismissing/ignoring the prompt alone cannot update the executable.
  expect(
    vi.mocked(invoke).mock.calls.filter(([command]) => command === "update_ytdlp"),
  ).toHaveLength(0);
  await manager.state.handleSourceChange(tool, "system");
  await manager.state.handleSourceChange(tool, "managed");
  staleDialog?.onPositiveClick?.({} as MouseEvent);
  await settle();
  expect(
    vi.mocked(invoke).mock.calls.filter(([command]) => command === "update_ytdlp"),
  ).toHaveLength(0);

  await manager.state.handleCheckUpdate(tool);
  vi.mocked(window.$dialog.warning).mock.calls[1][0]?.onPositiveClick?.({} as MouseEvent);
  await settle();
  expect(invoke).toHaveBeenCalledWith("update_ytdlp", {
    expectedSource: "managed",
    expectedChannel: "stable",
  });
});

test("a channel switch invalidates the earlier check and keeps a same-version native replacement available", async () => {
  const manager = await mountManager("managed");
  const tool = manager.state.tools[0];
  const finish = deferredCheck(nativeReplacement);
  const oldCheck = manager.state.handleCheckUpdate(tool);
  await settle();
  await manager.state.handleChannelChange("nightly");
  // The old response must neither erase the new native flag nor open a second modal.
  finish({ ...systemUpdate, updateAvailable: false });
  await oldCheck;
  expect(manager.status.toolUpdates["yt-dlp"]?.nativeArchitectureUpgrade).toBe(true);
  expect(window.$dialog.warning).toHaveBeenCalledTimes(1);
  vi.mocked(window.$dialog.warning).mock.calls[0][0]?.onPositiveClick?.({} as MouseEvent);
  await settle();
  expect(invoke).toHaveBeenCalledWith("update_ytdlp", {
    expectedSource: "managed",
    expectedChannel: "nightly",
  });
});
