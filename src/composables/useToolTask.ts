import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import i18n from "@/locales";

export type ToolTaskStatus = "running" | "completed" | "failed" | "cancelled" | "interrupted";

export interface ToolTaskState {
  toolId: string;
  runId: string;
  status: ToolTaskStatus;
  url: string;
  stage: string | null;
  progress: number | null;
  error: string | null;
  startedAt: number;
  updatedAt: number;
}

export interface ToolResultRecord {
  toolId: string;
  runId: string;
  resultType: "json" | "paged";
  resultJson: string | null;
  total: number;
  completedAt: number;
}

const t = i18n.global.t;

/**
 * 工具页只观察 Rust 后台任务：状态通过事件同步，结果始终独立读取。
 * 页面卸载只解除监听，不会取消后台任务；终止必须显式调用 cancel()。
 */
export const useToolTask = <T>(toolId: string) => {
  const state = ref<ToolTaskState | null>(null);
  const resultMeta = ref<ToolResultRecord | null>(null);
  const result = shallowRef<T | null>(null);
  let unlisten: UnlistenFn | null = null;

  const running = computed(() => state.value?.status === "running");

  const loadResult = async () => {
    const record = await invoke<ToolResultRecord | null>("tool_get_result", { toolId });
    resultMeta.value = record;
    if (record?.resultType === "json" && record.resultJson) {
      result.value = JSON.parse(record.resultJson) as T;
    }
    return record;
  };

  const refresh = async () => {
    const previous = state.value;
    const snapshot = await invoke<ToolTaskState | null>("tool_get_task_state", { toolId });
    // 查询期间收到的新状态优先于旧快照。
    if (state.value === previous) {
      state.value = snapshot;
      if (snapshot?.status === "interrupted") {
        window.$message.warning(t("toolbox.taskInterrupted"));
      }
    }
    await loadResult();
  };

  const start = async (url: string, params: Record<string, unknown>) => {
    const initialState = await invoke<ToolTaskState>("tool_start_task", {
      toolId,
      url,
      params,
    });
    // 同一任务的事件可能先于启动响应到达，不能用旧快照盖掉已收到的状态。
    if (state.value?.runId !== initialState.runId) {
      state.value = initialState;
    }
  };

  /** 终止后台任务：Rust 侧会杀掉进程树并把状态置为 cancelled */
  const cancel = async () => {
    await invoke("tool_cancel_task", { toolId });
  };

  onMounted(async () => {
    unlisten = await listen<ToolTaskState>("tool-task-state-changed", async ({ payload }) => {
      if (payload.toolId !== toolId) return;
      state.value = payload;
      if (payload.status === "completed") await loadResult();
      // cancelled / failed 的提示由常驻的底栏统一发出，避免用户不在本页时收不到
    });
    await refresh();
  });

  onUnmounted(() => {
    unlisten?.();
    unlisten = null;
  });

  return { state, result, resultMeta, running, start, cancel, refresh, loadResult };
};
