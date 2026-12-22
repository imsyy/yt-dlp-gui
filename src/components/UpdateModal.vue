<script setup lang="ts">
import { check } from "@tauri-apps/plugin-updater";
import { relaunch } from "@tauri-apps/plugin-process";
import { getVersion } from "@tauri-apps/api/app";
import { openUrl } from "@tauri-apps/plugin-opener";
import { getReleaseNotesLink, renderReleaseNotes } from "@/utils/release-notes";
import { useStatusStore } from "@/stores/status";
import { useI18n } from "vue-i18n";

const { t } = useI18n();
const statusStore = useStatusStore();

const notesHtml = computed(() => renderReleaseNotes(statusStore.updateNotes || ""));

const handleNotesClick = async (event: MouseEvent): Promise<void> => {
  const link = event.target instanceof Element ? event.target.closest("a") : null;
  if (!link) return;
  event.preventDefault();
  const url = getReleaseNotesLink(link.dataset.releaseUrl ?? "");
  if (!url) return;
  try {
    await openUrl(url);
  } catch (error) {
    console.error("Failed to open release notes link:", error);
  }
};

const currentVersion = ref("");
const downloading = ref(false);
const progress = ref(0);
const contentLength = ref(0);
const downloaded = ref(0);

onMounted(async () => {
  currentVersion.value = await getVersion();
});

const handleUpdate = async () => {
  downloading.value = true;
  progress.value = 0;
  try {
    const update = await check();
    if (!update) return;

    await update.downloadAndInstall((event) => {
      if (event.event === "Started") {
        contentLength.value = event.data.contentLength || 0;
        downloaded.value = 0;
      } else if (event.event === "Progress") {
        downloaded.value += event.data.chunkLength;
        if (contentLength.value > 0) {
          progress.value = Math.round((downloaded.value / contentLength.value) * 100);
        }
      }
    });

    window.$message.success(t("settings.appUpdateSuccess"));
    await relaunch();
  } catch (e: unknown) {
    window.$message.error(t("settings.appUpdateFailed", { e }));
  } finally {
    downloading.value = false;
  }
};

const handleClose = () => {
  if (!downloading.value) {
    statusStore.showUpdateModal = false;
  }
};
</script>

<template>
  <n-modal
    v-model:show="statusStore.showUpdateModal"
    preset="card"
    :title="$t('settings.appNewVersionFound')"
    size="small"
    :bordered="false"
    :closable="!downloading"
    :mask-closable="!downloading"
    :close-on-esc="!downloading"
    content-scrollable
    :segmented="{ action: 'soft' }"
    :style="{ width: '520px', maxWidth: 'calc(100vw - 32px)', maxHeight: '80vh' }"
    @after-leave="progress = 0"
  >
    <n-flex vertical :size="16">
      <n-flex align="center" :size="8">
        <n-tag size="small" round>v{{ currentVersion }}</n-tag>
        <n-icon :size="14" :depth="3">
          <icon-mdi-arrow-right />
        </n-icon>
        <n-tag type="primary" :bordered="false" size="small" round>
          v{{ statusStore.updateVersion }}
        </n-tag>
      </n-flex>

      <n-flex v-if="statusStore.updateNotes" vertical :size="8">
        <n-text depth="3" style="font-size: 13px">
          {{ $t("settings.appUpdateNotes") }}
        </n-text>
        <div class="update-notes" @click="handleNotesClick" @auxclick.prevent v-html="notesHtml" />
      </n-flex>
    </n-flex>

    <template #action>
      <n-flex vertical :size="8">
        <n-collapse-transition :show="downloading">
          <n-flex vertical :size="4">
            <n-text depth="3" style="font-size: 12px">
              {{ $t("settings.appUpdating") }}
            </n-text>
            <n-progress
              type="line"
              :percentage="progress"
              :processing="true"
              :height="20"
              :border-radius="4"
              indicator-placement="inside"
            />
          </n-flex>
        </n-collapse-transition>
        <n-flex justify="end" :size="8">
          <n-button :disabled="downloading" strong secondary @click="handleClose">
            {{ $t("settings.appUpdateLater") }}
          </n-button>
          <n-button type="primary" :loading="downloading" strong secondary @click="handleUpdate">
            {{ $t("settings.appUpdateNow") }}
          </n-button>
        </n-flex>
      </n-flex>
    </template>
  </n-modal>
</template>

<style scoped lang="scss">
.update-notes {
  font-size: 13px;
  line-height: 1.6;
  overflow-wrap: anywhere;
  user-select: text;

  :deep(*) {
    user-select: text;
  }

  :deep(h1),
  :deep(h2),
  :deep(h3),
  :deep(h4),
  :deep(h5),
  :deep(h6) {
    margin: 0.9em 0 0.35em;
    line-height: 1.35;
  }

  :deep(h1) {
    font-size: 1.28em;
  }

  :deep(h2) {
    font-size: 1.18em;
  }

  :deep(h3) {
    font-size: 1.08em;
  }

  :deep(p),
  :deep(pre),
  :deep(ul),
  :deep(ol) {
    margin: 0.45em 0;
  }

  :deep(ul),
  :deep(ol) {
    padding-inline-start: 1.5em;
  }

  :deep(pre) {
    white-space: pre-wrap;
  }

  :deep(a) {
    color: inherit;
    text-decoration: underline;
    text-underline-offset: 2px;
  }

  > :deep(:first-child) {
    margin-top: 0;
  }
}
</style>
