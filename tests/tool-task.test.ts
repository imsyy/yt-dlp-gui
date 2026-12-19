import { beforeEach, expect, test, vi } from "vitest";
import { invoke } from "@tauri-apps/api/core";
import { useToolTask, type ToolTaskState } from "@/composables/useToolTask";

const lifecycle = vi.hoisted(() => ({
  mount: undefined as (() => Promise<void>) | undefined,
  event: undefined as ((event: { payload: ToolTaskState }) => Promise<void>) | undefined,
}));

vi.mock("vue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("vue")>()),
  onMounted: (callback: () => Promise<void>) => {
    lifecycle.mount = callback;
  },
  onUnmounted: () => {},
}));

vi.mock("@tauri-apps/api/event", () => ({
  listen: vi.fn(async (_event, handler) => {
    lifecycle.event = handler;
    return vi.fn();
  }),
}));

vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn() }));
vi.mock("@/locales", () => ({ default: { global: { t: (key: string) => key } } }));

const running: ToolTaskState = {
  toolId: "compress",
  runId: "compress-1",
  status: "running",
  url: "input.mp4",
  stage: "preparing",
  progress: 0,
  error: null,
  startedAt: 1,
  updatedAt: 1,
};

beforeEach(() => {
  lifecycle.mount = undefined;
  lifecycle.event = undefined;
  vi.mocked(invoke).mockReset();
});

test("keeps a fast failure delivered before the start command returns", async () => {
  const failed: ToolTaskState = {
    ...running,
    status: "failed",
    error: "err_compress_output_exists",
    updatedAt: 2,
  };
  vi.mocked(invoke).mockImplementation(async (command) => {
    if (command !== "tool_start_task") return null;
    await lifecycle.event!({ payload: failed });
    return running;
  });
  const tool = useToolTask("compress");
  await lifecycle.mount!();

  await tool.start("input.mp4", {});

  expect(tool.state.value).toEqual(failed);
  expect(tool.running.value).toBe(false);
});

test("accepts the initial state for a new run when no event has arrived yet", async () => {
  vi.mocked(invoke).mockImplementation(async (command) => {
    if (command === "tool_get_task_state") return { ...running, runId: "old", status: "completed" };
    return command === "tool_start_task" ? running : null;
  });
  const tool = useToolTask("compress");
  await lifecycle.mount!();

  await tool.start("input.mp4", {});

  expect(tool.state.value).toEqual(running);
  expect(tool.running.value).toBe(true);
});

test("keeps a task event delivered during the initial status read", async () => {
  const failed: ToolTaskState = { ...running, status: "failed", updatedAt: 2 };
  let resolveSnapshot!: (state: ToolTaskState) => void;
  const snapshot = new Promise<ToolTaskState>((resolve) => {
    resolveSnapshot = resolve;
  });
  vi.mocked(invoke).mockImplementation(async (command) =>
    command === "tool_get_task_state" ? snapshot : null,
  );
  const tool = useToolTask("compress");
  const mounting = lifecycle.mount!();
  await vi.waitFor(() =>
    expect(invoke).toHaveBeenCalledWith("tool_get_task_state", { toolId: "compress" }),
  );

  await lifecycle.event!({ payload: failed });
  resolveSnapshot(running);
  await mounting;

  expect(tool.state.value).toEqual(failed);
  expect(tool.running.value).toBe(false);
});
