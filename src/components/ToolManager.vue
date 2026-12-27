<script setup lang="ts">
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { writeText } from "@tauri-apps/plugin-clipboard-manager";
import { open } from "@tauri-apps/plugin-dialog";
import { useI18n } from "vue-i18n";
import { useSettingStore } from "@/stores/setting";
import { useStatusStore } from "@/stores/status";
import { formatError } from "@/utils/format";
import type {
  ToolOperationProgress,
  ToolSource,
  ToolStatus,
  ToolUpdateCheck,
  YtdlpChannel,
} from "@/types";

type ToolKey = "yt-dlp" | "deno" | "ffmpeg";
type SelectableToolSource = Exclude<ToolSource, "custom">;

interface ToolDefinition {
  key: ToolKey;
  title: string;
  description: string;
  statusCommand: string;
  installCommand: string;
  updateCommand?: string;
}

interface OperationState {
  active: boolean;
  operation: "install" | "update";
  stage: ToolOperationProgress["stage"];
  percent: number | null;
}

const { t } = useI18n();
const settingStore = useSettingStore();
const statusStore = useStatusStore();
const runtimeLabels = { deno: "Deno", node: "Node.js", bun: "Bun", quickjs: "QuickJS" };
const isSystemRuntime = (tool: ToolKey) => tool === "deno" && settingStore.jsRuntime !== "deno";
const isLocalYtdlp = (tool: ToolKey) => tool === "yt-dlp" && settingStore.ytdlpSource === "local";
const localPathInput = ref(settingStore.ytdlpLocalPath);
const savingLocalPath = ref(false);

const tools = computed<ToolDefinition[]>(() => [
  {
    key: "yt-dlp",
    title: "yt-dlp",
    description: t("settings.ytdlpDesc"),
    statusCommand: "get_ytdlp_status",
    installCommand: "download_ytdlp",
    updateCommand: "update_ytdlp",
  },
  {
    key: "deno",
    title:
      settingStore.jsRuntime === "deno"
        ? t("settings.denoTitle")
        : runtimeLabels[settingStore.jsRuntime],
    description:
      settingStore.jsRuntime === "deno" ? t("settings.denoDesc") : t("settings.jsRuntimeHint"),
    statusCommand: "get_js_runtime_status",
    installCommand: "download_deno",
    updateCommand: "update_deno",
  },
  {
    key: "ffmpeg",
    title: "FFmpeg + FFprobe",
    description: t("settings.ffmpegDesc"),
    statusCommand: "get_ffmpeg_status",
    installCommand: "download_ffmpeg",
    updateCommand: "update_ffmpeg",
  },
]);

const statuses = reactive<Record<ToolKey, ToolStatus | null>>({
  "yt-dlp": null,
  deno: null,
  ffmpeg: null,
});
const checking = reactive<Record<ToolKey, boolean>>({
  "yt-dlp": true,
  deno: true,
  ffmpeg: true,
});
const refreshing = ref(false);
const checkingUpdates = reactive<Record<ToolKey, boolean>>({
  "yt-dlp": false,
  deno: false,
  ffmpeg: false,
});
const operations = reactive<Record<ToolKey, OperationState>>({
  "yt-dlp": { active: false, operation: "install", stage: "downloading", percent: null },
  deno: { active: false, operation: "install", stage: "downloading", percent: null },
  ffmpeg: { active: false, operation: "install", stage: "downloading", percent: null },
});

const sourceOptions = computed(() => [
  { label: t("settings.sourceManaged"), value: "managed" },
  { label: t("settings.sourceSystem"), value: "system" },
]);
const getSourceOptions = (tool: ToolKey) =>
  tool === "yt-dlp"
    ? [...sourceOptions.value, { label: t("settings.sourceLocal"), value: "local" }]
    : sourceOptions.value;

/** yt-dlp 发行通道：专有名词，无需翻译 */
const ytdlpChannelOptions: { label: string; value: YtdlpChannel }[] = [
  { label: "Stable", value: "stable" },
  { label: "Nightly", value: "nightly" },
  { label: "Master", value: "master" },
];

const getSource = (tool: ToolKey): SelectableToolSource => {
  if (isSystemRuntime(tool)) return "system";
  if (tool === "yt-dlp") return settingStore.ytdlpSource;
  if (tool === "deno") return settingStore.denoSource;
  return settingStore.ffmpegSource;
};

const setSource = (tool: ToolKey, value: SelectableToolSource) => {
  if (tool === "yt-dlp") settingStore.ytdlpSource = value;
  else if (value !== "local") {
    if (tool === "deno") settingStore.denoSource = value;
    else settingStore.ffmpegSource = value;
  }
};

const updateIds: Record<ToolKey, number> = { "yt-dlp": 0, deno: 0, ffmpeg: 0 };
const invalidateUpdateCheck = (key: ToolKey) => {
  updateIds[key]++;
  checkingUpdates[key] = false;
  statusStore.toolUpdates[key] = null;
};

const applySources = () =>
  invoke("set_tool_sources", {
    ytdlp: settingStore.ytdlpSource,
    deno: settingStore.denoSource,
    ffmpeg: settingStore.ffmpegSource,
    ytdlpLocalPath: settingStore.ytdlpLocalPath,
  });

/** 将前端持久化的 yt-dlp 通道同步到后端（后端通道状态随应用重启丢失，以前端为准） */
const applyYtdlpChannel = () => invoke("set_ytdlp_channel", { channel: settingStore.ytdlpChannel });

const refreshIds: Record<ToolKey, number> = { "yt-dlp": 0, deno: 0, ffmpeg: 0 };
const refreshTool = async (tool: ToolDefinition) => {
  const refreshId = ++refreshIds[tool.key];
  const runtime = settingStore.jsRuntime;
  const source = getSource(tool.key);
  const localPath = settingStore.ytdlpLocalPath;
  const isCurrent = () =>
    refreshId === refreshIds[tool.key] &&
    source === getSource(tool.key) &&
    (tool.key !== "deno" || runtime === settingStore.jsRuntime) &&
    (tool.key !== "yt-dlp" || localPath === settingStore.ytdlpLocalPath);
  checking[tool.key] = true;
  try {
    const status = await invoke<ToolStatus>(tool.statusCommand);
    if (isCurrent()) statuses[tool.key] = status;
  } catch (e: unknown) {
    if (isCurrent()) {
      statuses[tool.key] = null;
      window.$message.error(t("settings.toolStatusFailed", { tool: tool.title, e }));
    }
  } finally {
    if (refreshId === refreshIds[tool.key]) checking[tool.key] = false;
  }
};

const refreshAll = async () => {
  refreshing.value = true;
  tools.value.forEach((tool) => {
    checking[tool.key] = true;
  });
  try {
    await applyYtdlpChannel();
    await applySources();
    await invoke("set_js_runtime", { runtime: settingStore.jsRuntime });
    await Promise.all(tools.value.map(refreshTool));
  } catch (e: unknown) {
    window.$message.error(t("settings.toolStatusFailed", { tool: t("settings.toolManager"), e }));
  } finally {
    tools.value.forEach((tool) => {
      checking[tool.key] = false;
    });
    refreshing.value = false;
  }
};

const handleSourceChange = async (tool: ToolDefinition, value: SelectableToolSource) => {
  checking[tool.key] = true;
  try {
    setSource(tool.key, value);
    statuses[tool.key] = null;
    await applySources();
    await refreshTool(tool);
  } catch (e: unknown) {
    window.$message.error(t("settings.toolStatusFailed", { tool: tool.title, e }));
  } finally {
    checking[tool.key] = false;
  }
};

const handleLocalPathApply = async () => {
  if (statuses["yt-dlp"]?.source === "custom") return;
  savingLocalPath.value = true;
  settingStore.ytdlpLocalPath = localPathInput.value;
  statuses["yt-dlp"] = null;
  try {
    await applySources();
    await refreshTool(tools.value[0]);
  } catch (e: unknown) {
    window.$message.error(t("settings.toolStatusFailed", { tool: "yt-dlp", e }));
  } finally {
    savingLocalPath.value = false;
  }
};

const handleSelectLocalPath = async () => {
  try {
    const selected = await open({ multiple: false, title: t("settings.selectYtdlpExecutable") });
    if (typeof selected !== "string") return;
    localPathInput.value = selected;
    await handleLocalPathApply();
  } catch (e: unknown) {
    window.$message.error(t("common.saveFailed", { e }));
  }
};

const runOperation = async (
  tool: ToolDefinition,
  operation: "install" | "update",
  command: string,
  isCurrent = () => true,
) => {
  if (!isCurrent()) return;
  const source = getSource(tool.key);
  const channel = settingStore.ytdlpChannel;
  const state = operations[tool.key];
  state.active = true;
  state.operation = operation;
  state.stage = operation === "install" ? "downloading" : "updating";
  state.percent = null;
  try {
    // yt-dlp 下载/更新都使用当前所选通道的构建仓库，先同步再执行
    if (tool.key === "yt-dlp") await applyYtdlpChannel();
    if (!isCurrent()) return;
    if (tool.key === "yt-dlp" && operation === "update") {
      await invoke(command, { expectedSource: source, expectedChannel: channel });
    } else {
      await invoke(command);
    }
    window.$message.success(
      operation === "install"
        ? t("settings.toolInstallComplete", { tool: tool.title })
        : t("settings.toolUpdateComplete", { tool: tool.title }),
    );
    await refreshTool(tool);
    if (tool.key === "yt-dlp" && statuses["yt-dlp"]?.isManaged) {
      // 本次安装/更新的是内置 yt-dlp，记录其构建通道，用于跨通道切换（含降级）判断
      settingStore.ytdlpInstalledChannel = channel;
    }
    // 已更新到最新，清除之前检测到的更新标记
    statusStore.toolUpdates[tool.key] = null;
  } catch (e: unknown) {
    window.$message.error(t("settings.toolOperationFailed", { tool: tool.title, e }));
  } finally {
    state.active = false;
  }
};

const handleInstall = async (tool: ToolDefinition) => {
  if (
    isLocalYtdlp(tool.key) ||
    isSystemRuntime(tool.key) ||
    statuses[tool.key]?.source === "custom"
  ) {
    return;
  }
  if (getSource(tool.key) === "system") {
    setSource(tool.key, "managed");
    await applySources();
  }
  await runOperation(tool, "install", tool.installCommand);
};

const handleUpdate = (tool: ToolDefinition, isCurrent = () => true) => {
  if (
    isLocalYtdlp(tool.key) ||
    isSystemRuntime(tool.key) ||
    statuses[tool.key]?.source === "custom"
  ) {
    return;
  }
  const command = tool.updateCommand || tool.installCommand;
  return runOperation(tool, "update", command, isCurrent);
};

/** 通用的更新确认框：显示当前/最新版本，确认后更新 */
const showUpdateConfirmDialog = (
  tool: ToolDefinition,
  result: ToolUpdateCheck,
  isCurrent: () => boolean,
) => {
  const canConfirm = () =>
    isCurrent() &&
    (!result.nativeArchitectureUpgrade ||
      (tool.key === "yt-dlp" &&
        getSource(tool.key) === "managed" &&
        statuses[tool.key]?.isManaged === true));
  if (!canConfirm()) return;
  window.$dialog.warning({
    title: t("settings.toolUpdateAvailable", { tool: tool.title }),
    content: t("settings.toolUpdateConfirm", {
      current: result.nativeArchitectureUpgrade
        ? `${result.currentVersion} (x64)`
        : result.currentVersion,
      latest: result.nativeArchitectureUpgrade
        ? `${result.latestVersion} (ARM64)`
        : result.latestVersion,
    }),
    positiveText: t("settings.updateNow"),
    negativeText: t("common.cancel"),
    onPositiveClick: () => {
      if (canConfirm() && !operations[tool.key].active) void handleUpdate(tool, canConfirm);
    },
  });
};

const handleCheckUpdate = async (tool: ToolDefinition, channelSwitch = false) => {
  const key = tool.key;
  const checkId = ++updateIds[key];
  const isCurrent = () => checkId === updateIds[key];
  checkingUpdates[key] = true;
  try {
    // yt-dlp 按当前所选通道检查对应仓库的最新构建，先同步通道再检查
    if (key === "yt-dlp") await applyYtdlpChannel();
    if (!isCurrent()) return;
    const result = await invoke<ToolUpdateCheck>("check_tool_update", { tool: key });
    if (!isCurrent()) return;
    // 跨通道同版本且无需换架构时，只更新已安装通道记录。
    if (
      channelSwitch &&
      result.currentVersion === result.latestVersion &&
      !result.nativeArchitectureUpgrade
    ) {
      settingStore.ytdlpInstalledChannel = settingStore.ytdlpChannel;
      statusStore.toolUpdates[key] = null;
      window.$message.success(t("settings.alreadyLatest"));
      return;
    }
    const updateAvailable = channelSwitch || result.updateAvailable;
    // 记录当前检测结果，过期的检测不能更新标记或打开确认框。
    statusStore.toolUpdates[key] = updateAvailable ? { ...result, updateAvailable } : null;
    if (!updateAvailable) {
      window.$message.success(t("settings.alreadyLatest"));
      return;
    }
    showUpdateConfirmDialog(tool, result, isCurrent);
  } catch (e: unknown) {
    if (isCurrent())
      window.$message.error(t("settings.toolUpdateCheckFailed", { tool: tool.title, e }));
  } finally {
    if (isCurrent()) checkingUpdates[key] = false;
  }
};

/** 切换 yt-dlp 发行通道；内置版本已安装时先检查新通道是否有更新，有才弹窗确认下载 */
const handleChannelChange = async (value: YtdlpChannel) => {
  const previous = settingStore.ytdlpChannel;
  if (value === previous) return;
  settingStore.ytdlpChannel = value;
  const changeId = updateIds["yt-dlp"];
  try {
    await applyYtdlpChannel();
  } catch (e: unknown) {
    if (changeId === updateIds["yt-dlp"]) {
      settingStore.ytdlpChannel = previous;
      window.$message.error(t("settings.toolOperationFailed", { tool: "yt-dlp", e }));
    }
    return;
  }
  if (changeId !== updateIds["yt-dlp"]) return;
  const tool = tools.value.find((item) => item.key === "yt-dlp");
  if (!tool || isLocalYtdlp("yt-dlp") || statuses["yt-dlp"]?.source === "custom") return;
  if (!statuses["yt-dlp"]?.installed) return;
  // 系统版本直接走常规检测；内置版本跨通道时还允许降级。
  const channelSwitch =
    getSource("yt-dlp") !== "system" && settingStore.ytdlpInstalledChannel !== value;
  await handleCheckUpdate(tool, channelSwitch);
};

/** 该工具是否有检测到的可用更新 */
const hasToolUpdate = (tool: ToolKey) =>
  !isLocalYtdlp(tool) &&
  statuses[tool]?.canUpdate === true &&
  statusStore.toolUpdates[tool]?.updateAvailable === true;

const toolTagType = (tool: ToolKey) => {
  if (statuses[tool]?.runnable === false) return "error";
  if (!isSystemRuntime(tool) && hasToolUpdate(tool)) return "warning";
  return statuses[tool]?.runnable ? "success" : "error";
};

const toolTagText = (tool: ToolKey) => {
  if (!statuses[tool]?.installed) return t("settings.notInstalled");
  if (!statuses[tool]?.runnable) return t("settings.toolNotRunnable");
  if (!isSystemRuntime(tool) && hasToolUpdate(tool)) return t("settings.updateAvailable");
  return t("settings.installed");
};

const stageLabel = (state: OperationState) => {
  const key = `settings.toolStage.${state.stage}`;
  return t(key);
};

const progressPercentage = (state: OperationState) =>
  state.percent == null ? 100 : Math.round(state.percent);

const progressAriaValue = (state: OperationState) =>
  state.percent == null ? undefined : Math.round(state.percent);

const copyToolValue = async (label: string, value: string) => {
  if (!value) return;
  try {
    await writeText(value);
    window.$message.success(t("settings.toolValueCopied", { label }));
  } catch {
    window.$message.error(t("clipboard.writeFailed"));
  }
};

let unlistenProgress: (() => void) | null = null;

// 配置一变化就使旧检查及其确认回调失效，即使之后切回原配置。
watch(
  [
    () => settingStore.ytdlpSource,
    () => settingStore.ytdlpChannel,
    () => settingStore.ytdlpLocalPath,
  ],
  () => invalidateUpdateCheck("yt-dlp"),
  { flush: "sync" },
);
watch(
  [() => settingStore.denoSource, () => settingStore.jsRuntime],
  () => invalidateUpdateCheck("deno"),
  { flush: "sync" },
);
watch(
  () => settingStore.ffmpegSource,
  () => invalidateUpdateCheck("ffmpeg"),
  { flush: "sync" },
);

watch(
  () => settingStore.ytdlpLocalPath,
  (path) => {
    localPathInput.value = path;
  },
);

watch(
  () => settingStore.jsRuntime,
  () => {
    statuses.deno = null;
    void refreshAll();
  },
);

onMounted(async () => {
  unlistenProgress = await listen<ToolOperationProgress>("tool-operation-progress", (event) => {
    const payload = event.payload;
    const state = operations[payload.tool];
    state.active = payload.stage !== "complete";
    state.operation = payload.operation;
    state.stage = payload.stage;
    state.percent = payload.percent;
  });
  await refreshAll();
});

onUnmounted(() => {
  for (const tool of tools.value) updateIds[tool.key]++;
  unlistenProgress?.();
});
</script>

<template>
  <n-card :title="$t('settings.toolManager')" size="small" class="tool-manager section-card">
    <template #header-extra>
      <n-button size="small" strong secondary :loading="refreshing" @click="refreshAll">
        <template #icon>
          <n-icon><icon-mdi-refresh /></n-icon>
        </template>
        {{ $t("common.refresh") }}
      </n-button>
    </template>

    <div class="tool-list">
      <n-spin
        v-for="tool in tools"
        :key="tool.key"
        :show="checking[tool.key]"
        size="small"
        class="tool-row"
      >
        <section class="tool-row-content">
          <n-flex justify="space-between" align="center" class="tool-header">
            <div class="tool-heading">
              <n-text strong>{{ tool.title }}</n-text>
              <n-tag v-if="statuses[tool.key]" size="small" round :type="toolTagType(tool.key)">
                {{ toolTagText(tool.key) }}
              </n-tag>
            </div>
            <n-flex align="center" :size="8" :wrap="false" class="tool-controls">
              <n-select
                :value="getSource(tool.key)"
                :options="getSourceOptions(tool.key)"
                size="small"
                :disabled="
                  checking[tool.key] ||
                  operations[tool.key].active ||
                  isSystemRuntime(tool.key) ||
                  statuses[tool.key]?.source === 'custom'
                "
                class="source-select"
                @update:value="(value: SelectableToolSource) => handleSourceChange(tool, value)"
              />
              <n-button
                v-if="
                  !isSystemRuntime(tool.key) &&
                  !isLocalYtdlp(tool.key) &&
                  !statuses[tool.key]?.runnable &&
                  statuses[tool.key]?.source !== 'custom'
                "
                type="primary"
                strong
                secondary
                size="small"
                :disabled="checking[tool.key] || operations[tool.key].active"
                @click="handleInstall(tool)"
              >
                {{
                  getSource(tool.key) === "system"
                    ? $t("settings.installManaged")
                    : $t("common.download")
                }}
              </n-button>
              <n-button
                v-else-if="
                  !isSystemRuntime(tool.key) &&
                  !isLocalYtdlp(tool.key) &&
                  statuses[tool.key]?.canUpdate
                "
                strong
                secondary
                size="small"
                :loading="checkingUpdates[tool.key]"
                :disabled="checking[tool.key] || operations[tool.key].active"
                @click="handleCheckUpdate(tool)"
              >
                {{ $t("settings.checkUpdate") }}
              </n-button>
              <n-tooltip v-else>
                <template #trigger>
                  <n-button size="small" secondary disabled>
                    {{
                      statuses[tool.key]?.source === "custom"
                        ? $t("settings.cliManaged")
                        : isLocalYtdlp(tool.key)
                          ? $t("settings.localManaged")
                          : $t("settings.systemManaged")
                    }}
                  </n-button>
                </template>
                {{
                  statuses[tool.key]?.source === "custom"
                    ? $t("settings.cliManagedHint")
                    : isLocalYtdlp(tool.key)
                      ? $t("settings.localManagedHint")
                      : $t("settings.systemManagedHint")
                }}
              </n-tooltip>
            </n-flex>
          </n-flex>
          <n-text depth="3" class="tool-description">{{ tool.description }}</n-text>

          <div v-if="isLocalYtdlp(tool.key)" class="local-path-settings">
            <n-text depth="3">{{ $t("settings.ytdlpLocalPathHint") }}</n-text>
            <n-flex :wrap="false" align="center">
              <n-input
                v-model:value="localPathInput"
                :aria-label="$t('settings.ytdlpLocalPath')"
                :placeholder="$t('settings.ytdlpLocalPath')"
                :disabled="savingLocalPath || statuses[tool.key]?.source === 'custom'"
                :status="statuses[tool.key]?.error ? 'error' : undefined"
                @keydown.enter="handleLocalPathApply"
              />
              <n-button
                secondary
                :disabled="savingLocalPath || statuses[tool.key]?.source === 'custom'"
                @click="handleSelectLocalPath"
              >
                {{ $t("common.select") }}
              </n-button>
              <n-button
                secondary
                strong
                :loading="savingLocalPath"
                :disabled="statuses[tool.key]?.source === 'custom'"
                @click="handleLocalPathApply"
              >
                {{ $t("common.save") }}
              </n-button>
            </n-flex>
          </div>
          <n-text v-if="statuses[tool.key]?.error" type="error" class="tool-error" role="alert">
            {{ formatError(statuses[tool.key]?.error || "") }}
          </n-text>

          <div v-if="tool.key === 'yt-dlp' && !isLocalYtdlp(tool.key)" class="channel-row">
            <n-text depth="3" class="channel-label">
              {{ $t("settings.ytdlpChannel") }}
            </n-text>
            <n-select
              :value="settingStore.ytdlpChannel"
              :options="ytdlpChannelOptions"
              size="small"
              :disabled="
                checking[tool.key] ||
                operations[tool.key].active ||
                statuses[tool.key]?.source === 'custom'
              "
              class="channel-select"
              @update:value="(value: YtdlpChannel) => handleChannelChange(value)"
            />
          </div>

          <dl class="tool-meta">
            <div class="tool-meta-row">
              <dt>
                <n-text depth="3">{{ $t("settings.version") }}</n-text>
              </dt>
              <dd>
                <n-ellipsis :line-clamp="1" :tooltip="{ width: 480 }" class="tool-value">
                  <n-text strong>{{ statuses[tool.key]?.version || "—" }}</n-text>
                </n-ellipsis>
                <n-tooltip>
                  <template #trigger>
                    <n-button
                      quaternary
                      circle
                      size="tiny"
                      :disabled="!statuses[tool.key]?.version"
                      :aria-label="$t('common.copy')"
                      @click="
                        copyToolValue($t('settings.version'), statuses[tool.key]?.version || '')
                      "
                    >
                      <template #icon>
                        <n-icon><icon-mdi-content-copy /></n-icon>
                      </template>
                    </n-button>
                  </template>
                  {{ $t("common.copy") }}
                </n-tooltip>
                <n-text
                  v-if="!isSystemRuntime(tool.key) && hasToolUpdate(tool.key)"
                  type="warning"
                  class="latest-hint"
                  :title="$t('settings.latestVersion')"
                >
                  →
                  {{
                    (statusStore.toolUpdates[tool.key]?.latestVersion ?? "") +
                    (statusStore.toolUpdates[tool.key]?.nativeArchitectureUpgrade ? " (ARM64)" : "")
                  }}
                </n-text>
              </dd>
            </div>
            <div class="tool-meta-row">
              <dt>
                <n-text depth="3">{{ $t("settings.path") }}</n-text>
              </dt>
              <dd>
                <n-ellipsis :line-clamp="1" :tooltip="{ width: 560 }" class="tool-value">
                  {{ statuses[tool.key]?.path || "—" }}
                </n-ellipsis>
                <n-tooltip>
                  <template #trigger>
                    <n-button
                      quaternary
                      circle
                      size="tiny"
                      :disabled="!statuses[tool.key]?.path"
                      :aria-label="$t('common.copy')"
                      @click="copyToolValue($t('settings.path'), statuses[tool.key]?.path || '')"
                    >
                      <template #icon>
                        <n-icon><icon-mdi-content-copy /></n-icon>
                      </template>
                    </n-button>
                  </template>
                  {{ $t("common.copy") }}
                </n-tooltip>
              </dd>
            </div>
          </dl>

          <n-collapse-transition :show="!isSystemRuntime(tool.key) && operations[tool.key].active">
            <div class="operation-progress" aria-live="polite">
              <div class="progress-label">
                <n-text depth="2">{{ stageLabel(operations[tool.key]) }}</n-text>
                <n-text v-if="operations[tool.key].percent != null" class="progress-number">
                  {{ Math.round(operations[tool.key].percent || 0) }}%
                </n-text>
              </div>
              <n-progress
                type="line"
                :percentage="progressPercentage(operations[tool.key])"
                :processing="operations[tool.key].percent == null"
                :aria-valuenow="progressAriaValue(operations[tool.key])"
                :aria-valuetext="
                  operations[tool.key].percent == null
                    ? stageLabel(operations[tool.key])
                    : undefined
                "
                :show-indicator="false"
                :height="8"
                :border-radius="4"
              />
            </div>
          </n-collapse-transition>
        </section>
      </n-spin>
    </div>
  </n-card>
</template>

<style scoped lang="scss">
.tool-list {
  display: flex;
  flex-direction: column;
}

.tool-row {
  padding: 12px 0;

  &:first-child {
    padding-top: 0;
  }

  &:last-child {
    padding-bottom: 0;
  }

  & + & {
    border-top: 1px solid var(--n-border-color);
  }
}

.tool-row-content {
  display: flex;
  flex-direction: column;
}

.tool-heading {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.progress-label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.tool-description {
  display: block;
  margin-top: 2px;
  font-size: 13px;
  text-wrap: pretty;
}

.local-path-settings {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 8px;
  font-size: 12px;
}

.tool-error {
  display: block;
  margin-top: 8px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 12px;
}

.channel-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
}

.channel-label {
  font-size: 12px;
  white-space: nowrap;
}

.channel-select {
  width: 220px;
}

.tool-meta {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 4px 8px;
  margin: 8px 0 0;
  font-size: 12px;
}

.tool-meta-row {
  display: contents;

  dt {
    align-self: center;
    margin: 0;
    white-space: nowrap;
  }

  dd {
    display: flex;
    align-items: center;
    gap: 4px;
    min-width: 0;
    margin: 0;
  }
}

.tool-value {
  display: block;
  flex: 0 1 auto;
  min-width: 0;
}

.latest-hint {
  flex-shrink: 0;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.tool-controls {
  flex-shrink: 0;
}

.source-select {
  width: 132px;
}

.operation-progress {
  margin-top: 10px;
}

.progress-label {
  margin-bottom: 5px;
  font-size: 12px;
}

.progress-number {
  font-variant-numeric: tabular-nums;
}
</style>
