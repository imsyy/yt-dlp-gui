<script setup lang="ts">
import { invoke } from "@tauri-apps/api/core";
import { open, save } from "@tauri-apps/plugin-dialog";
import { openPath, revealItemInDir } from "@tauri-apps/plugin-opener";
import { formatDuration, formatFileSize, showErrorDialog } from "@/utils/format";
import { goToolList } from "@/utils/toolbox";
import { useStatusStore } from "@/stores/status";
import { useToolTask } from "@/composables/useToolTask";
import { useI18n } from "vue-i18n";
import type { AvailableVideoEncoders, MediaProbeInfo, VideoCompressResult } from "@/types";

type CompressPresetKey = "balanced" | "highQuality" | "smallSize" | "custom";
type HwAccelType = "none" | "nvenc" | "qsv" | "amf" | "videotoolbox";
type ContainerFormat = "mp4" | "mkv" | "webm";
type VideoCodecFamily = "h264" | "hevc" | "vp9";
type EncodePreset = "ultrafast" | "fast" | "medium" | "slow";
type ResolutionOption = "original" | "1080p" | "720p" | "480p";
type AudioMode = "aac_128" | "aac_192" | "aac_320" | "opus_96" | "flac" | "copy" | "mute";
type RateControlMode = "crf" | "vbr";
type PixFmtOption = "yuv420p" | "yuv420p10le";
type TuneOption = "none" | "film" | "animation" | "grain" | "stillimage";

const { t } = useI18n();
const router = useRouter();
const statusStore = useStatusStore();

const goBack = () => goToolList(router);

const inputPath = ref("");
const outputPath = ref("");
const probing = ref(false);
const probingEncoders = ref(false);
const probeInfo = ref<MediaProbeInfo | null>(null);
const availableEncoders = ref<AvailableVideoEncoders | null>(null);

const activePreset = ref<CompressPresetKey>("balanced");
const hwAccel = ref<HwAccelType>("none");
const container = ref<ContainerFormat>("mp4");
const codecFamily = ref<VideoCodecFamily>("h264");
const crf = ref(23);
const encodePreset = ref<EncodePreset>("medium");
const resolution = ref<ResolutionOption>("original");
const audioMode = ref<AudioMode>("aac_128");

// 高级参数（默认折叠）
const rateControl = ref<RateControlMode>("crf");
const videoBitrateKbps = ref<number>(2500);
const maxBitrateKbps = ref<number | null>(null);
const targetFps = ref<number>(0);
const pixFmt = ref<PixFmtOption>("yuv420p");
const tune = ref<TuneOption>("none");
const extraArgs = ref("");

const {
  state: taskState,
  result: taskResult,
  running: loading,
  start,
  cancel,
} = useToolTask<VideoCompressResult>("compress");

const videoExtensions = ["mp4", "mkv", "mov", "avi", "webm", "flv", "ts", "m4v", "wmv"];

const resolvedVideoCodec = computed(() => {
  if (container.value === "webm" || codecFamily.value === "vp9") {
    return "libvpx-vp9";
  }
  const family = codecFamily.value;
  if (hwAccel.value === "nvenc") return family === "hevc" ? "hevc_nvenc" : "h264_nvenc";
  if (hwAccel.value === "qsv") return family === "hevc" ? "hevc_qsv" : "h264_qsv";
  if (hwAccel.value === "amf") return family === "hevc" ? "hevc_amf" : "h264_amf";
  if (hwAccel.value === "videotoolbox") {
    return family === "hevc" ? "hevc_videotoolbox" : "h264_videotoolbox";
  }
  return family === "hevc" ? "libx265" : "libx264";
});

const isSoftwareX264OrX265 = computed(
  () => resolvedVideoCodec.value === "libx264" || resolvedVideoCodec.value === "libx265",
);

const supportsPreset = computed(
  () =>
    resolvedVideoCodec.value !== "libvpx-vp9" &&
    !resolvedVideoCodec.value.endsWith("_videotoolbox"),
);

const hwAccelOptions = computed(() => {
  const enc = availableEncoders.value;
  if (probingEncoders.value) {
    return [{ label: t("toolbox.compressHwDetecting"), value: "none" }];
  }
  const noneLabel =
    enc && enc.hwAccels.length === 0
      ? t("toolbox.compressHwNoneUnavailable")
      : t("toolbox.compressHwNone");
  const base = [{ label: noneLabel, value: "none" }];
  if (!enc || container.value === "webm") {
    return base;
  }
  return [
    ...base,
    ...enc.hwAccels.map((item) => ({
      label: item.label,
      value: item.id,
    })),
  ];
});

const hwAccelDisabled = computed(
  () =>
    loading.value ||
    probingEncoders.value ||
    container.value === "webm" ||
    (availableEncoders.value !== null && availableEncoders.value.hwAccels.length === 0),
);

const codecFamilyOptions = computed(() => {
  if (container.value === "webm") {
    return [{ label: "VP9 (libvpx-vp9)", value: "vp9" }];
  }
  const suffix = hwAccel.value === "none" ? "" : ` · ${hwAccel.value.toUpperCase()}`;
  return [
    {
      label: hwAccel.value === "none" ? "H.264 (libx264)" : `H.264${suffix}`,
      value: "h264",
    },
    {
      label: hwAccel.value === "none" ? "H.265 / HEVC (libx265)" : `H.265 / HEVC${suffix}`,
      value: "hevc",
    },
  ];
});

const audioOptions = computed(() => {
  const base =
    container.value === "webm"
      ? [{ label: "Opus 96 kbps", value: "opus_96" }]
      : [
          { label: "AAC 128 kbps", value: "aac_128" },
          { label: "AAC 192 kbps", value: "aac_192" },
          { label: "AAC 320 kbps", value: "aac_320" },
        ];
  const lossless = container.value === "mkv" ? [{ label: "FLAC (无损)", value: "flac" }] : [];
  return [
    ...base,
    ...lossless,
    { label: t("toolbox.compressAudioCopy"), value: "copy" },
    { label: t("toolbox.compressAudioMute"), value: "mute" },
  ];
});

const buildDefaultOutputPath = (sourcePath: string, ext: ContainerFormat): string => {
  const trimmed = sourcePath.trim();
  if (!trimmed) return "";
  const lastSlash = Math.max(trimmed.lastIndexOf("\\"), trimmed.lastIndexOf("/"));
  const dir = lastSlash >= 0 ? trimmed.slice(0, lastSlash + 1) : "";
  const filename = lastSlash >= 0 ? trimmed.slice(lastSlash + 1) : trimmed;
  const dotIndex = filename.lastIndexOf(".");
  const stem = dotIndex > 0 ? filename.slice(0, dotIndex) : filename;
  return `${dir}${stem}_compressed.${ext}`;
};

const replaceOutputExt = (targetPath: string, ext: ContainerFormat): string => {
  const trimmed = targetPath.trim();
  if (!trimmed) return "";
  const lastSlash = Math.max(trimmed.lastIndexOf("\\"), trimmed.lastIndexOf("/"));
  const dotIndex = trimmed.lastIndexOf(".");
  if (dotIndex > lastSlash) {
    return `${trimmed.slice(0, dotIndex)}.${ext}`;
  }
  return `${trimmed}.${ext}`;
};

const loadAvailableEncoders = async () => {
  probingEncoders.value = true;
  try {
    availableEncoders.value = await invoke<AvailableVideoEncoders>("tool_get_video_encoders");
  } catch {
    availableEncoders.value = null;
  } finally {
    probingEncoders.value = false;
  }
};

const probeInputFile = async (path: string) => {
  const trimmed = path.trim();
  if (!trimmed) {
    probeInfo.value = null;
    return;
  }
  probing.value = true;
  try {
    probeInfo.value = await invoke<MediaProbeInfo>("tool_probe_media", { path: trimmed });
  } catch (e: unknown) {
    probeInfo.value = null;
    const msg = String(e);
    if (/err_ffmpeg_not_installed/.test(msg)) {
      statusStore.showFfmpegSetupModal = true;
    } else {
      showErrorDialog(msg);
    }
  } finally {
    probing.value = false;
  }
};

const handleSelectInput = async () => {
  if (loading.value) return;
  const selected = await open({
    title: t("toolbox.compressSelectInput"),
    multiple: false,
    filters: [{ name: t("toolbox.videoFiles"), extensions: videoExtensions }],
  });
  if (!selected || Array.isArray(selected)) return;
  inputPath.value = selected;
  outputPath.value = buildDefaultOutputPath(selected, container.value);
  await probeInputFile(selected);
  if (!availableEncoders.value) {
    void loadAvailableEncoders();
  }
};

const handleSelectOutput = async () => {
  if (loading.value) return;
  const defaultPath =
    outputPath.value.trim() || buildDefaultOutputPath(inputPath.value, container.value);
  const selected = await save({
    title: t("toolbox.compressSelectOutput"),
    defaultPath: defaultPath || `compressed.${container.value}`,
    filters: [{ name: container.value.toUpperCase(), extensions: [container.value] }],
  });
  if (selected) {
    outputPath.value = selected;
  }
};

const applyPreset = (presetKey: Exclude<CompressPresetKey, "custom">) => {
  activePreset.value = presetKey;
  rateControl.value = "crf";
  if (presetKey === "balanced") {
    container.value = "mp4";
    codecFamily.value = "h264";
    crf.value = 23;
    encodePreset.value = "medium";
    resolution.value = "original";
    audioMode.value = "aac_128";
  } else if (presetKey === "highQuality") {
    container.value = "mp4";
    codecFamily.value = "h264";
    crf.value = 18;
    encodePreset.value = "slow";
    resolution.value = "original";
    audioMode.value = "aac_192";
  } else if (presetKey === "smallSize") {
    container.value = "mp4";
    codecFamily.value = "hevc";
    crf.value = 28;
    encodePreset.value = "medium";
    resolution.value = "720p";
    audioMode.value = "aac_128";
  }
  if (outputPath.value.trim()) {
    outputPath.value = replaceOutputExt(outputPath.value, container.value);
  }
};

const handleContainerChange = (next: ContainerFormat) => {
  container.value = next;
  activePreset.value = "custom";
  if (next === "webm") {
    hwAccel.value = "none";
    codecFamily.value = "vp9";
    if (audioMode.value !== "mute" && audioMode.value !== "copy") {
      audioMode.value = "opus_96";
    }
  } else {
    if (codecFamily.value === "vp9") {
      codecFamily.value = "h264";
    }
    if (audioMode.value === "opus_96" || (audioMode.value === "flac" && next !== "mkv")) {
      audioMode.value = "aac_128";
    }
  }
  if (outputPath.value.trim()) {
    outputPath.value = replaceOutputExt(outputPath.value, next);
  }
};

const handleHwAccelChange = (next: HwAccelType) => {
  hwAccel.value = next;
  activePreset.value = "custom";
  if (next !== "none" && container.value === "webm") {
    handleContainerChange("mp4");
  }
};

const markCustom = () => {
  activePreset.value = "custom";
};

const canStart = computed(
  () => Boolean(inputPath.value.trim()) && Boolean(outputPath.value.trim()) && !probing.value,
);

const progressPercent = computed(() => {
  const value = taskState.value?.progress;
  if (typeof value !== "number" || !Number.isFinite(value)) return 0;
  return Math.min(100, Math.max(0, Number(value.toFixed(1))));
});

const crfHint = computed(() => {
  if (rateControl.value === "vbr") return t("toolbox.compressCrfDisabledVbr");
  if (crf.value <= 19) return t("toolbox.compressCrfHigh");
  if (crf.value <= 25) return t("toolbox.compressCrfBalanced");
  return t("toolbox.compressCrfSmall");
});

const handleStart = async () => {
  const src = inputPath.value.trim();
  const dst = outputPath.value.trim();
  if (!src || !dst) return;
  try {
    await start(src, {
      outputPath: dst,
      container: container.value,
      videoCodec: resolvedVideoCodec.value,
      rateControl: rateControl.value,
      crf: crf.value,
      videoBitrateKbps: videoBitrateKbps.value,
      maxBitrateKbps: maxBitrateKbps.value,
      preset: encodePreset.value,
      resolution: resolution.value,
      fps: targetFps.value > 0 ? targetFps.value : null,
      pixFmt: pixFmt.value,
      tune: isSoftwareX264OrX265.value ? tune.value : "none",
      audioMode: audioMode.value,
      extraArgs: extraArgs.value.trim(),
    });
  } catch (e: unknown) {
    const msg = String(e);
    if (/err_ffmpeg_not_installed/.test(msg)) {
      statusStore.showFfmpegSetupModal = true;
    } else {
      showErrorDialog(msg);
    }
  }
};

const handleStop = async () => {
  try {
    await cancel();
  } catch (e: unknown) {
    showErrorDialog(String(e));
  }
};

const savedRatioText = computed(() => {
  const res = taskResult.value;
  if (!res || res.inputSize <= 0) return null;
  const diff = res.inputSize - res.outputSize;
  const pct = Math.abs((diff / res.inputSize) * 100).toFixed(1);
  return {
    reduced: diff >= 0,
    percent: pct,
  };
});

const handleOpenFile = async () => {
  if (!taskResult.value?.outputPath) return;
  try {
    await openPath(taskResult.value.outputPath);
  } catch (e: unknown) {
    showErrorDialog(String(e));
  }
};

const handleRevealFolder = async () => {
  if (!taskResult.value?.outputPath) return;
  try {
    await revealItemInDir(taskResult.value.outputPath);
  } catch (e: unknown) {
    showErrorDialog(String(e));
  }
};

onMounted(() => {
  void loadAvailableEncoders();
});

watch(
  taskState,
  (state) => {
    if (state?.url && !inputPath.value) {
      inputPath.value = state.url;
    }
    if (state?.status === "failed" && state.error && /err_ffmpeg_not_installed/.test(state.error)) {
      statusStore.showFfmpegSetupModal = true;
    }
  },
  { immediate: true },
);

watch(
  taskResult,
  (res) => {
    if (res?.outputPath && !outputPath.value) {
      outputPath.value = res.outputPath;
    }
  },
  { immediate: true },
);
</script>

<template>
  <n-flex vertical :size="12">
    <n-flex align="center" :size="8">
      <n-button strong secondary size="small" @click="goBack">
        <template #icon>
          <n-icon><icon-mdi-arrow-left /></n-icon>
        </template>
        {{ $t("common.back") }}
      </n-button>
      <n-text strong style="font-size: 15px">{{ $t("toolbox.compressTitle") }}</n-text>
    </n-flex>

    <!-- 输入文件卡片 -->
    <n-card size="small">
      <n-flex vertical :size="12">
        <n-text depth="3" style="font-size: 13px">
          {{ $t("toolbox.compressPageDesc") }}
        </n-text>

        <n-flex :size="8" :wrap="false">
          <n-input
            v-model:value="inputPath"
            :placeholder="$t('toolbox.compressInputPlaceholder')"
            :disabled="loading"
            readonly
            style="flex: 1"
          />
          <n-button
            strong
            secondary
            :disabled="loading"
            :loading="probing"
            @click="handleSelectInput"
          >
            <template #icon>
              <n-icon><icon-mdi-folder-open-outline /></n-icon>
            </template>
            {{ $t("toolbox.compressSelectInput") }}
          </n-button>
        </n-flex>

        <n-flex v-if="probeInfo" :size="6" align="center">
          <n-tag size="small" :bordered="false" type="info">
            {{ formatFileSize(probeInfo.fileSize) }}
          </n-tag>
          <n-tag v-if="probeInfo.width && probeInfo.height" size="small" :bordered="false">
            {{ probeInfo.width }}×{{ probeInfo.height }}
          </n-tag>
          <n-tag v-if="probeInfo.fps" size="small" :bordered="false">{{ probeInfo.fps }} fps</n-tag>
          <n-tag v-if="probeInfo.duration" size="small" :bordered="false">
            {{ formatDuration(probeInfo.duration) }}
          </n-tag>
          <n-tag v-if="probeInfo.videoCodec" size="small" :bordered="false">
            {{ probeInfo.videoCodec }}
            <template v-if="probeInfo.audioCodec">/ {{ probeInfo.audioCodec }}</template>
          </n-tag>
        </n-flex>
      </n-flex>
    </n-card>

    <!-- 压制参数配置卡片 -->
    <n-card size="small" :title="$t('toolbox.compressSettingsTitle')">
      <template #header-extra>
        <n-flex :size="6">
          <n-button
            size="tiny"
            :type="activePreset === 'balanced' ? 'primary' : 'default'"
            :secondary="activePreset !== 'balanced'"
            :disabled="loading"
            @click="applyPreset('balanced')"
          >
            {{ $t("toolbox.compressPresetBalanced") }}
          </n-button>
          <n-button
            size="tiny"
            :type="activePreset === 'highQuality' ? 'primary' : 'default'"
            :secondary="activePreset !== 'highQuality'"
            :disabled="loading"
            @click="applyPreset('highQuality')"
          >
            {{ $t("toolbox.compressPresetHighQuality") }}
          </n-button>
          <n-button
            size="tiny"
            :type="activePreset === 'smallSize' ? 'primary' : 'default'"
            :secondary="activePreset !== 'smallSize'"
            :disabled="loading"
            @click="applyPreset('smallSize')"
          >
            {{ $t("toolbox.compressPresetSmallSize") }}
          </n-button>
        </n-flex>
      </template>

      <n-flex vertical :size="14">
        <n-grid :cols="2" :x-gap="12" :y-gap="12" responsive="screen" item-responsive>
          <n-gi span="2 s:1">
            <n-flex vertical :size="4">
              <n-text depth="3" style="font-size: 12px">{{ $t("toolbox.compressFormat") }}</n-text>
              <n-select
                :value="container"
                :disabled="loading"
                :options="[
                  { label: 'MP4', value: 'mp4' },
                  { label: 'MKV', value: 'mkv' },
                  { label: 'WebM', value: 'webm' },
                ]"
                @update:value="handleContainerChange"
              />
            </n-flex>
          </n-gi>

          <n-gi span="2 s:1">
            <n-flex vertical :size="4">
              <n-text depth="3" style="font-size: 12px">
                {{ $t("toolbox.compressVideoCodec") }}
              </n-text>
              <n-select
                v-model:value="codecFamily"
                :disabled="loading"
                :options="codecFamilyOptions"
                @update:value="markCustom"
              />
            </n-flex>
          </n-gi>

          <n-gi span="2 s:1">
            <n-flex vertical :size="4">
              <n-text depth="3" style="font-size: 12px">
                {{ $t("toolbox.compressResolution") }}
              </n-text>
              <n-select
                v-model:value="resolution"
                :disabled="loading"
                :options="[
                  { label: $t('toolbox.compressResOriginal'), value: 'original' },
                  { label: '1080p', value: '1080p' },
                  { label: '720p', value: '720p' },
                  { label: '480p', value: '480p' },
                ]"
                @update:value="markCustom"
              />
            </n-flex>
          </n-gi>

          <n-gi span="2 s:1">
            <n-flex vertical :size="4">
              <n-text depth="3" style="font-size: 12px">
                {{ $t("toolbox.compressEncodePreset") }}
              </n-text>
              <n-select
                v-model:value="encodePreset"
                :disabled="loading || !supportsPreset"
                :options="[
                  { label: $t('toolbox.compressSpeedFastest'), value: 'ultrafast' },
                  { label: $t('toolbox.compressSpeedFast'), value: 'fast' },
                  { label: $t('toolbox.compressSpeedMedium'), value: 'medium' },
                  { label: $t('toolbox.compressSpeedSlow'), value: 'slow' },
                ]"
                @update:value="markCustom"
              />
            </n-flex>
          </n-gi>

          <n-gi span="2 s:1">
            <n-flex vertical :size="4">
              <n-text depth="3" style="font-size: 12px">
                {{ $t("toolbox.compressAudioMode") }}
              </n-text>
              <n-select
                v-model:value="audioMode"
                :disabled="loading"
                :options="audioOptions"
                @update:value="markCustom"
              />
            </n-flex>
          </n-gi>

          <n-gi span="2 s:1">
            <n-flex vertical :size="4">
              <n-text depth="3" style="font-size: 12px">{{ $t("toolbox.compressHwAccel") }}</n-text>
              <n-select
                :value="hwAccel"
                :disabled="hwAccelDisabled"
                :loading="probingEncoders"
                :options="hwAccelOptions"
                @update:value="handleHwAccelChange"
              />
            </n-flex>
          </n-gi>

          <n-gi span="2">
            <n-flex vertical :size="4">
              <n-flex justify="space-between" align="center">
                <n-text depth="3" style="font-size: 12px">
                  {{ $t("toolbox.compressCrfLabel", { crf }) }}
                </n-text>
                <n-text depth="3" style="font-size: 12px">{{ crfHint }}</n-text>
              </n-flex>
              <n-slider
                v-model:value="crf"
                :min="15"
                :max="35"
                :step="1"
                :disabled="loading || rateControl === 'vbr'"
                @update:value="markCustom"
              />
            </n-flex>
          </n-gi>
        </n-grid>

        <!-- 高级参数折叠面板 -->
        <n-collapse>
          <n-collapse-item :title="$t('toolbox.compressAdvancedTitle')" name="advanced">
            <n-grid :cols="2" :x-gap="12" :y-gap="12" responsive="screen" item-responsive>
              <n-gi span="2 s:1">
                <n-flex vertical :size="4">
                  <n-text depth="3" style="font-size: 12px">
                    {{ $t("toolbox.compressRateControl") }}
                  </n-text>
                  <n-select
                    v-model:value="rateControl"
                    :disabled="loading"
                    :options="[
                      { label: $t('toolbox.compressRateCrf'), value: 'crf' },
                      { label: $t('toolbox.compressRateVbr'), value: 'vbr' },
                    ]"
                    @update:value="markCustom"
                  />
                </n-flex>
              </n-gi>

              <n-gi span="2 s:1">
                <n-flex vertical :size="4">
                  <n-text depth="3" style="font-size: 12px">
                    {{ $t("toolbox.compressFps") }}
                  </n-text>
                  <n-select
                    v-model:value="targetFps"
                    :disabled="loading"
                    :options="[
                      { label: $t('toolbox.compressFpsOriginal'), value: 0 },
                      { label: '60 fps', value: 60 },
                      { label: '30 fps', value: 30 },
                      { label: '24 fps', value: 24 },
                    ]"
                    @update:value="markCustom"
                  />
                </n-flex>
              </n-gi>

              <n-gi v-if="rateControl === 'vbr'" span="2 s:1">
                <n-flex vertical :size="4">
                  <n-text depth="3" style="font-size: 12px">
                    {{ $t("toolbox.compressTargetBitrate") }}
                  </n-text>
                  <n-input-number
                    v-model:value="videoBitrateKbps"
                    :min="100"
                    :max="100000"
                    :step="250"
                    :disabled="loading"
                    style="width: 100%"
                  >
                    <template #suffix>kbps</template>
                  </n-input-number>
                </n-flex>
              </n-gi>

              <n-gi v-if="rateControl === 'vbr'" span="2 s:1">
                <n-flex vertical :size="4">
                  <n-text depth="3" style="font-size: 12px">
                    {{ $t("toolbox.compressMaxBitrate") }}
                  </n-text>
                  <n-input-number
                    v-model:value="maxBitrateKbps"
                    :min="100"
                    :max="200000"
                    :step="250"
                    :disabled="loading"
                    clearable
                    :placeholder="$t('toolbox.compressMaxBitratePlaceholder')"
                    style="width: 100%"
                  >
                    <template #suffix>kbps</template>
                  </n-input-number>
                </n-flex>
              </n-gi>

              <n-gi span="2 s:1">
                <n-flex vertical :size="4">
                  <n-text depth="3" style="font-size: 12px">
                    {{ $t("toolbox.compressPixFmt") }}
                  </n-text>
                  <n-select
                    v-model:value="pixFmt"
                    :disabled="loading"
                    :options="[
                      { label: $t('toolbox.compressPixFmt8bit'), value: 'yuv420p' },
                      { label: $t('toolbox.compressPixFmt10bit'), value: 'yuv420p10le' },
                    ]"
                    @update:value="markCustom"
                  />
                </n-flex>
              </n-gi>

              <n-gi span="2 s:1">
                <n-flex vertical :size="4">
                  <n-text depth="3" style="font-size: 12px">
                    {{ $t("toolbox.compressTune") }}
                  </n-text>
                  <n-select
                    v-model:value="tune"
                    :disabled="loading || !isSoftwareX264OrX265"
                    :options="[
                      { label: $t('toolbox.compressTuneNone'), value: 'none' },
                      { label: $t('toolbox.compressTuneFilm'), value: 'film' },
                      { label: $t('toolbox.compressTuneAnimation'), value: 'animation' },
                      { label: $t('toolbox.compressTuneGrain'), value: 'grain' },
                      { label: $t('toolbox.compressTuneStill'), value: 'stillimage' },
                    ]"
                    @update:value="markCustom"
                  />
                </n-flex>
              </n-gi>

              <n-gi span="2">
                <n-flex vertical :size="4">
                  <n-text depth="3" style="font-size: 12px">
                    {{ $t("toolbox.compressExtraArgs") }}
                  </n-text>
                  <n-input
                    v-model:value="extraArgs"
                    :placeholder="$t('toolbox.compressExtraArgsPlaceholder')"
                    :disabled="loading"
                    clearable
                  />
                </n-flex>
              </n-gi>
            </n-grid>
          </n-collapse-item>
        </n-collapse>

        <n-flex vertical :size="4">
          <n-text depth="3" style="font-size: 12px">{{ $t("toolbox.compressOutputPath") }}</n-text>
          <n-flex :size="8" :wrap="false">
            <n-input
              v-model:value="outputPath"
              :placeholder="$t('toolbox.compressOutputPlaceholder')"
              :disabled="loading"
              style="flex: 1"
            />
            <n-button strong secondary :disabled="loading" @click="handleSelectOutput">
              <template #icon>
                <n-icon><icon-mdi-content-save-outline /></n-icon>
              </template>
              {{ $t("common.saveAs") }}
            </n-button>
          </n-flex>
        </n-flex>

        <ToolTaskActions
          :loading="loading"
          :disabled="!canStart"
          @fetch="handleStart"
          @stop="handleStop"
        >
          <template #icon>
            <n-icon><icon-mdi-movie-cog-outline /></n-icon>
          </template>
          {{ $t("toolbox.compressStart") }}
        </ToolTaskActions>

        <n-flex v-if="loading" vertical :size="6">
          <n-progress
            type="line"
            :percentage="progressPercent"
            indicator-placement="inside"
            processing
          />
          <n-text depth="3" style="font-size: 12px">
            {{
              taskState?.stage === "compressing"
                ? $t("toolbox.compressRunning", { percent: progressPercent })
                : $t("toolbox.compressPreparing")
            }}
          </n-text>
        </n-flex>
      </n-flex>
    </n-card>

    <!-- 压制完成结果卡片 -->
    <n-card v-if="taskResult && !loading" size="small" :title="$t('toolbox.compressResultTitle')">
      <template #header-extra>
        <n-flex :size="8">
          <n-button size="small" secondary @click="handleOpenFile">
            <template #icon>
              <n-icon><icon-mdi-open-in-new /></n-icon>
            </template>
            {{ $t("common.open") }}
          </n-button>
          <n-button size="small" type="primary" secondary @click="handleRevealFolder">
            <template #icon>
              <n-icon><icon-mdi-folder-open-outline /></n-icon>
            </template>
            {{ $t("common.openFolder") }}
          </n-button>
        </n-flex>
      </template>

      <n-flex vertical :size="8">
        <n-flex align="center" :size="8">
          <n-text depth="3" style="font-size: 13px">
            {{ formatFileSize(taskResult.inputSize) }} →
          </n-text>
          <n-text strong style="font-size: 14px">
            {{ formatFileSize(taskResult.outputSize) }}
          </n-text>
          <n-tag
            v-if="savedRatioText"
            size="small"
            :bordered="false"
            :type="savedRatioText.reduced ? 'success' : 'warning'"
          >
            {{
              savedRatioText.reduced
                ? $t("toolbox.compressReduced", { percent: savedRatioText.percent })
                : $t("toolbox.compressIncreased", { percent: savedRatioText.percent })
            }}
          </n-tag>
          <n-text depth="3" style="font-size: 12px">
            ({{ (taskResult.elapsedMs / 1000).toFixed(1) }}s)
          </n-text>
        </n-flex>
        <n-text depth="3" style="font-size: 12px; word-break: break-all">
          {{ taskResult.outputPath }}
        </n-text>
      </n-flex>
    </n-card>
  </n-flex>
</template>
