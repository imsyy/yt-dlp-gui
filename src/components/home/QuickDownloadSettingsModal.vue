<script setup lang="ts">
import { useSettingStore } from "@/stores/setting";
import { useI18n } from "vue-i18n";
import { VIDEO_QUALITY_OPTIONS } from "@/utils/formats";
import { open } from "@tauri-apps/plugin-dialog";
import { createQuickPresetOptions } from "@/utils/download-preferences";
import { validateOutputTemplate } from "@/utils/output-template";
import DownloadDirCard from "@/components/DownloadDirCard.vue";

const show = defineModel<boolean>("show", { required: true });
const settingStore = useSettingStore();
const { t } = useI18n();
const selected = computed(() => settingStore.activeQuickPreset);
const options = computed(() => selected.value?.options ?? settingStore);
const presetName = ref("");
const presetOptions = computed(() => [
  { label: t("common.default"), value: "" },
  ...settingStore.quickPresets.map(({ id, name }) => ({ label: name, value: id })),
]);
const presetIndex = computed(() =>
  settingStore.quickPresets.findIndex(({ id }) => id === settingStore.quickPresetId),
);
const validName = computed(
  () =>
    Boolean(presetName.value.trim()) &&
    !settingStore.quickPresets.some(
      ({ id, name }) => id !== selected.value?.id && name === presetName.value.trim(),
    ),
);
const canCopy = computed(
  () =>
    Boolean(presetName.value.trim()) &&
    !settingStore.quickPresets.some(({ name }) => name === presetName.value.trim()),
);

watch([show, selected], () => {
  presetName.value = selected.value?.name ?? "";
});

const saveCopy = () => {
  if (!canCopy.value) return;
  const copy = selected.value
    ? { ...selected.value.options }
    : createQuickPresetOptions(settingStore);
  if (!selected.value)
    copy.quickCustomArgs = settingStore.quickCustomArgs || settingStore.defaultCustomArgs;
  const id = crypto.randomUUID();
  settingStore.quickPresets.push({ id, name: presetName.value.trim(), options: copy });
  settingStore.quickPresetId = id;
};

const rename = () => {
  if (selected.value && validName.value) selected.value.name = presetName.value.trim();
};

const movePreset = (direction: number) => {
  const from = presetIndex.value;
  const to = from + direction;
  if (from < 0 || to < 0 || to >= settingStore.quickPresets.length) return;
  const [preset] = settingStore.quickPresets.splice(from, 1);
  settingStore.quickPresets.splice(to, 0, preset);
};

const removePreset = () => {
  const index = presetIndex.value;
  if (index < 0) return;
  settingStore.quickPresetId = "";
  settingStore.quickPresets.splice(index, 1);
};

const selectDir = async () => {
  const preset = selected.value;
  const directory = await open({
    directory: true,
    multiple: false,
    title: t("downloadDir.selectDir"),
  });
  if (preset && typeof directory === "string" && settingStore.quickPresets.includes(preset)) {
    preset.options.downloadDir = directory;
  }
};

const qualityOptions = computed(() =>
  selected.value
    ? [{ label: t("settings.unlimited"), value: 0 }, ...VIDEO_QUALITY_OPTIONS]
    : VIDEO_QUALITY_OPTIONS,
);
const videoCodecs = ["all", "h264", "hevc", "av1", "vp9", "vp8"];
const audioCodecs = ["all", "aac", "opus", "vorbis", "mp3"];
const codecOptions = (codecs: string[]) =>
  codecs.map((value) => ({
    value,
    label: value === "all" ? t("settings.all") : value.toUpperCase(),
  }));

const audioFormats = computed(() => [
  { label: t("detail.noConversion"), value: "" },
  ...["opus", "mp3", "m4a", "flac", "wav", "aac", "vorbis"].map((value) => ({
    label: value.toUpperCase(),
    value,
  })),
]);
const invalidTemplate = computed(() =>
  Boolean(selected.value && validateOutputTemplate(selected.value.options.outputTemplate)),
);

const frameRateOptions = computed(() => [
  { label: t("common.default"), value: 0 },
  { label: "30 fps", value: 30 },
  { label: "60 fps", value: 60 },
]);

/** 与标准界面 ExtraOptionsCard 保持一致：空值显示“不转换 / 不限速”而非“—” */
const recodeOptions = computed(() => [
  { label: t("detail.noConversion"), value: "" },
  { label: "MP4", value: "mp4" },
  { label: "MKV", value: "mkv" },
  { label: "WebM", value: "webm" },
  { label: "MP3", value: "mp3" },
  { label: "M4A (AAC)", value: "m4a" },
  { label: "FLAC", value: "flac" },
]);

const remuxOptions = computed(() => [
  { label: t("common.default"), value: "" },
  { label: "MP4", value: "mp4" },
  { label: "MKV", value: "mkv" },
  { label: "WebM", value: "webm" },
  { label: "MOV", value: "mov" },
]);

const limitRateOptions = computed(() => [
  { label: t("detail.noLimit"), value: "" },
  { label: "500K/s", value: "500K" },
  { label: "1M/s", value: "1M" },
  { label: "2M/s", value: "2M" },
  { label: "5M/s", value: "5M" },
  { label: "10M/s", value: "10M" },
]);
</script>

<template>
  <n-modal
    v-model:show="show"
    preset="card"
    :title="$t('home.quickSettings')"
    size="small"
    :bordered="false"
    content-scrollable
    :segmented="{ action: 'soft' }"
    :style="{ width: '500px', maxHeight: '80vh' }"
  >
    <n-flex vertical :size="14">
      <n-flex vertical :size="8">
        <n-flex align="center" :size="8" :wrap="false">
          <n-text depth="3" class="option-label">{{ $t("home.quickPresets") }}</n-text>
          <n-select
            v-model:value="settingStore.quickPresetId"
            :options="presetOptions"
            size="small"
          />
        </n-flex>
        <n-flex align="center" :size="6" :wrap="false">
          <n-input
            v-model:value="presetName"
            :placeholder="$t('detail.processingPresetName')"
            :input-props="{ 'aria-label': $t('detail.processingPresetName') }"
            size="small"
          />
          <n-button size="small" :disabled="!canCopy" @click="saveCopy">
            {{ $t("common.saveAs") }}
          </n-button>
          <n-button
            v-if="selected"
            size="small"
            :disabled="!validName || presetName.trim() === selected.name"
            @click="rename"
          >
            {{ $t("home.renamePreset") }}
          </n-button>
        </n-flex>
        <n-flex v-if="selected" align="center" :size="6">
          <n-button
            size="small"
            :disabled="presetIndex <= 0"
            :aria-label="$t('home.movePresetUp')"
            @click="movePreset(-1)"
          >
            <template #icon>
              <n-icon><icon-mdi-chevron-up /></n-icon>
            </template>
          </n-button>
          <n-button
            size="small"
            :disabled="presetIndex >= settingStore.quickPresets.length - 1"
            :aria-label="$t('home.movePresetDown')"
            @click="movePreset(1)"
          >
            <template #icon>
              <n-icon><icon-mdi-chevron-down /></n-icon>
            </template>
          </n-button>
          <n-popconfirm @positive-click="removePreset">
            <template #trigger>
              <n-button size="small" type="error" secondary>{{ $t("common.remove") }}</n-button>
            </template>
            {{ $t("home.removePresetConfirm") }}
          </n-popconfirm>
        </n-flex>
      </n-flex>

      <n-divider style="margin: 0" />

      <DownloadDirCard v-if="!selected" plain />
      <template v-else>
        <n-flex align="center" :size="8" :wrap="false">
          <n-text depth="3" class="option-label">{{ $t("downloadDir.title") }}</n-text>
          <n-input
            :value="selected.options.downloadDir"
            readonly
            size="small"
            :placeholder="$t('downloadDir.notSet')"
          />
          <n-button size="small" @click="selectDir">{{ $t("common.select") }}</n-button>
        </n-flex>
        <n-flex vertical :size="6">
          <n-text depth="3">{{ $t("detail.filename") }}</n-text>
          <n-input
            v-model:value="selected.options.outputTemplate"
            size="small"
            :status="invalidTemplate ? 'error' : undefined"
          />
          <n-flex :size="6" :wrap="false">
            <n-input
              v-model:value="selected.options.filenamePrefix"
              size="small"
              :placeholder="$t('detail.filenamePrefix')"
            />
            <n-input
              v-model:value="selected.options.filenameSuffix"
              size="small"
              :placeholder="$t('detail.filenameSuffix')"
            />
          </n-flex>
        </n-flex>
      </template>

      <n-flex align="center" :size="8">
        <n-text depth="3" class="option-label">{{ $t("detail.downloadMethod") }}</n-text>
        <n-radio-group v-model:value="options.quickDownloadMode" size="small">
          <n-radio-button value="default">{{ $t("common.default") }}</n-radio-button>
          <n-radio-button value="video">{{ $t("detail.videoOnly") }}</n-radio-button>
          <n-radio-button value="audio">{{ $t("detail.audioOnly") }}</n-radio-button>
        </n-radio-group>
      </n-flex>

      <n-flex v-if="options.quickDownloadMode !== 'audio'" align="center" :size="8">
        <n-text depth="3" class="option-label">{{ $t("home.maxQuality") }}</n-text>
        <n-select
          v-model:value="options.quickMaxHeight"
          :options="qualityOptions"
          size="small"
          class="compact-select"
        />
      </n-flex>

      <n-flex v-if="options.quickDownloadMode !== 'audio'" align="center" :size="8">
        <n-text depth="3" class="option-label">{{ $t("home.quickPreferredFps") }}</n-text>
        <n-select
          v-model:value="options.quickPreferredFps"
          :aria-label="$t('home.quickPreferredFps')"
          :options="frameRateOptions"
          size="small"
          class="compact-select"
        />
      </n-flex>

      <template v-if="selected">
        <n-flex v-if="options.quickDownloadMode !== 'audio'" align="center" :size="8">
          <n-text depth="3" class="option-label">{{ $t("home.preferredVideoCodec") }}</n-text>
          <n-select
            v-model:value="selected.options.preferredVideoCodec"
            :options="codecOptions(videoCodecs)"
            size="small"
            class="compact-select"
          />
        </n-flex>
        <n-flex v-if="options.quickDownloadMode !== 'video'" align="center" :size="8">
          <n-text depth="3" class="option-label">{{ $t("home.preferredAudioCodec") }}</n-text>
          <n-select
            v-model:value="selected.options.preferredAudioCodec"
            :options="codecOptions(audioCodecs)"
            size="small"
            class="compact-select"
          />
        </n-flex>
        <n-flex v-if="options.quickDownloadMode === 'audio'" align="center" :size="8">
          <n-text depth="3" class="option-label">{{ $t("detail.audioFormat") }}</n-text>
          <n-select
            v-model:value="selected.options.audioConvertFormat"
            :options="audioFormats"
            size="small"
            class="compact-select"
          />
        </n-flex>
        <n-flex
          v-if="
            options.quickDownloadMode === 'audio' &&
            ['opus', 'mp3', 'm4a', 'aac', 'vorbis'].includes(selected.options.audioConvertFormat)
          "
          align="center"
          :size="8"
        >
          <n-text depth="3" class="option-label">{{ $t("home.audioQuality") }}</n-text>
          <n-select
            v-model:value="selected.options.audioQuality"
            :options="[
              { label: $t('common.default'), value: '' },
              ...['96K', '128K', '192K', '256K', '320K'].map((value) => ({
                label: value + 'bps',
                value,
              })),
            ]"
            size="small"
            class="compact-select"
          />
        </n-flex>
        <n-flex v-if="options.quickDownloadMode !== 'audio'" align="center" :size="8">
          <n-text depth="3" class="option-label">{{ $t("detail.subtitles") }}</n-text>
          <n-select
            v-model:value="selected.options.subtitleMode"
            :options="[
              { label: $t('home.noSubtitles'), value: 'none' },
              { label: $t('home.recipeSubtitleSidecar'), value: 'app' },
              { label: $t('home.recipeSubtitleEmbed'), value: 'embed' },
            ]"
            size="small"
          />
        </n-flex>
        <n-text
          v-if="
            options.quickDownloadMode !== 'audio' &&
            (options.quickMaxHeight > 0 || selected.options.subtitleMode !== 'none')
          "
          depth="3"
          style="font-size: 12px"
        >
          {{ $t("home.recipePlaylistHint") }}
        </n-text>
      </template>

      <n-flex :size="16" wrap>
        <n-flex v-if="!selected || options.quickDownloadMode !== 'audio'" align="center" :size="8">
          <n-text depth="3" class="option-label">{{ $t("detail.remuxFormat") }}</n-text>
          <n-select
            v-model:value="options.quickRemuxFormat"
            :options="remuxOptions"
            size="small"
            class="compact-select"
          />
        </n-flex>
        <n-flex v-if="!selected || options.quickDownloadMode !== 'audio'" align="center" :size="8">
          <n-text depth="3" class="option-label">{{ $t("detail.recodeFormat") }}</n-text>
          <n-select
            v-model:value="options.quickRecodeFormat"
            :options="recodeOptions"
            size="small"
            class="compact-select"
          />
        </n-flex>
        <n-flex align="center" :size="8">
          <n-text depth="3" class="option-label">{{ $t("detail.speedLimit") }}</n-text>
          <n-select
            v-model:value="options.quickLimitRate"
            :options="limitRateOptions"
            size="small"
            class="compact-select"
          />
        </n-flex>
      </n-flex>

      <n-flex align="center" :size="8" :wrap="false">
        <n-text depth="3" class="option-label">{{ $t("detail.ffmpegArgs") }}</n-text>
        <n-input
          v-model:value="options.quickFfmpegArgs"
          :placeholder="$t('detail.ffmpegArgsPlaceholder')"
          size="small"
          clearable
          class="ffmpeg-input"
        />
      </n-flex>

      <n-flex align="center" :size="8" :wrap="false">
        <n-text depth="3" class="option-label">{{ $t("detail.customArgs") }}</n-text>
        <n-input
          v-model:value="options.quickCustomArgs"
          :placeholder="$t('detail.customArgsPlaceholder')"
          size="small"
          clearable
          class="ffmpeg-input"
        />
      </n-flex>

      <n-text v-if="selected" depth="3" style="font-size: 12px">
        {{ $t("home.recipeArgsHint") }}
      </n-text>
      <n-divider style="margin: 0" />

      <n-flex :size="[16, 8]" wrap>
        <n-checkbox v-model:checked="options.quickEmbedThumbnail" size="small">
          {{ $t("detail.embedThumbnail") }}
        </n-checkbox>
        <n-checkbox v-model:checked="options.quickWriteThumbnail" size="small">
          {{ $t("detail.writeThumbnail") }}
        </n-checkbox>
        <n-checkbox v-model:checked="options.quickWriteDescription" size="small">
          {{ $t("detail.writeDescription") }}
        </n-checkbox>
        <n-checkbox v-model:checked="options.quickEmbedMetadata" size="small">
          {{ $t("detail.embedMetadata") }}
        </n-checkbox>
        <n-checkbox v-model:checked="options.quickEmbedChapters" size="small">
          {{ $t("detail.embedChapters") }}
        </n-checkbox>
        <n-checkbox v-model:checked="options.quickSponsorblockRemove" size="small">
          {{ $t("detail.skipSponsor") }}
        </n-checkbox>
        <n-checkbox
          v-if="!selected || options.quickDownloadMode !== 'audio'"
          v-model:checked="options.quickNoMerge"
          size="small"
        >
          {{ $t("detail.noMerge") }}
        </n-checkbox>
      </n-flex>
    </n-flex>

    <template #action>
      <n-flex justify="end">
        <n-button size="small" type="primary" :disabled="invalidTemplate" @click="show = false">
          {{ $t("common.save") }}
        </n-button>
      </n-flex>
    </template>
  </n-modal>
</template>

<style scoped lang="scss">
.option-label {
  min-width: 56px;
  flex-shrink: 0;
  font-size: 13px;
  white-space: nowrap;
}

.compact-select {
  width: 110px;
}

.ffmpeg-input {
  min-width: 0;
  flex: 1;
}
</style>
