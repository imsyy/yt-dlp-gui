<script setup lang="ts">
import { writeText } from "@tauri-apps/plugin-clipboard-manager";
import { openUrl } from "@tauri-apps/plugin-opener";
import { useI18n } from "vue-i18n";
import { useArchiveBatchStore } from "@/stores/archiveBatch";
import { useChannelArchive } from "@/composables/useChannelArchive";
import { showErrorDialog } from "@/utils/format";
import { goToolList } from "@/utils/toolbox";
import type { ChannelRecord, ChannelVideoRecord } from "@/types";

const { t } = useI18n();
const router = useRouter();
const archiveBatch = useArchiveBatchStore();

const goBack = () => goToolList(router);

const {
  channels,
  channelsLoading,
  hasCustomOrder,
  moveChannel,
  resetChannelOrder,
  activeChannel,
  activeChannelId,
  videos,
  videosLoading,
  markingVideos,
  markVideosDownloaded,
  total,
  contentType,
  searchQuery,
  sortBy,
  sortOrder,
  syncTabs,
  sleepInterval,
  syncProgress,
  enrichProgress,
  selectChannel,
  handleChannelAdded,
  startSync,
  cancelSync,
  startEnrich,
  cancelEnrich,
  removeChannel,
  canExportVideos,
  exportVideos,
} = useChannelArchive();

const showAddModal = ref(false);

/** 当前频道的实时同步进度 */
const activeProgress = computed(() =>
  activeChannel.value ? (syncProgress.value[activeChannel.value.id] ?? null) : null,
);

/** 当前频道的日期校准进度（与同步共用“忙”态展示，不区分任务种类） */
const activeEnrich = computed(() =>
  activeChannel.value ? (enrichProgress.value[activeChannel.value.id] ?? null) : null,
);

const enriching = computed(() => activeEnrich.value?.status === "enriching");

/** 当前频道的校准进度文本 */
const enrichText = computed(() => {
  const p = activeEnrich.value;
  if (!p || p.status !== "enriching") return null;
  return t("channelArchive.enrichProgress", {
    done: p.done,
    total: p.total,
    fixed: p.fixed,
  });
});

/** 正在校准的频道 ID 列表，供左侧列表打 tag */
const enrichingIds = computed(() =>
  Object.values(enrichProgress.value)
    .filter((p) => p.status === "enriching")
    .map((p) => p.channelId),
);

/** 复制视频链接到剪贴板 */
const copyLink = async (video: ChannelVideoRecord) => {
  try {
    await writeText(video.url);
    window.$message.success(t("channelArchive.linkCopied"));
  } catch {
    window.$message.error(t("clipboard.writeFailed"));
  }
};

/** 在系统浏览器中打开链接 */
const openInBrowser = async (url: string) => {
  try {
    await openUrl(url);
  } catch (error: unknown) {
    showErrorDialog(String(error));
  }
};

/** 发送单个视频到主页解析下载 */
const sendToDownload = (video: ChannelVideoRecord) => {
  void router.push({ name: "home", query: { url: video.url, _t: String(Date.now()) } });
};

/** 批量发送选中视频到主页下载 */
const sendBatchToDownload = (selected: ChannelVideoRecord[]) => {
  const sessionId = archiveBatch.enqueue(selected.map((video) => video.url));
  void router.push({
    name: "home",
    query: { archiveBatch: sessionId, _t: String(Date.now()) },
  });
};

/** 删除频道前二次确认 */
const confirmRemoveChannel = (channel: ChannelRecord) => {
  window.$dialog.warning({
    title: t("channelArchive.deleteChannel"),
    content: t("channelArchive.deleteConfirm", {
      name: channel.title,
      count: channel.videoCount,
    }),
    positiveText: t("common.confirm"),
    negativeText: t("common.cancel"),
    onPositiveClick: () => removeChannel(channel.id),
  });
};
</script>

<template>
  <n-flex vertical :size="12" class="channel-archive-page">
    <n-flex align="center" justify="space-between" :wrap="false">
      <n-flex align="center" :size="8">
        <n-button strong secondary size="small" @click="goBack">
          <template #icon>
            <n-icon><icon-mdi-arrow-left /></n-icon>
          </template>
          {{ $t("common.back") }}
        </n-button>
        <n-text strong style="font-size: 15px">{{ $t("channelArchive.title") }}</n-text>
      </n-flex>

      <n-button type="primary" size="small" @click="showAddModal = true">
        <template #icon>
          <n-icon><icon-mdi-plus /></n-icon>
        </template>
        {{ $t("channelArchive.addChannel") }}
      </n-button>
    </n-flex>

    <n-flex :size="12" :wrap="false" class="archive-body">
      <ChannelListCard
        :channels="channels"
        :loading="channelsLoading"
        :active-id="activeChannelId"
        :has-custom-order="hasCustomOrder"
        :enriching-ids="enrichingIds"
        @select="selectChannel"
        @move="moveChannel"
        @reset-order="resetChannelOrder"
        @open="openInBrowser($event.url)"
        @remove="confirmRemoveChannel"
      />

      <n-flex v-if="activeChannel" vertical :size="12" style="flex: 1; min-width: 0; min-height: 0">
        <ChannelDetailCard
          v-model:sync-tabs="syncTabs"
          v-model:sleep-interval="sleepInterval"
          :channel="activeChannel"
          :progress="activeProgress"
          :enriching="enriching"
          :enrich-text="enrichText"
          :can-export="canExportVideos"
          @sync="startSync"
          @cancel="cancelSync(activeChannel.id)"
          @cancel-enrich="cancelEnrich(activeChannel.id)"
          @enrich-gap="startEnrich(activeChannel.id)"
          @export="exportVideos"
          @open="openInBrowser(activeChannel.url)"
        />

        <ChannelVideoTable
          v-model:content-type="contentType"
          v-model:search-query="searchQuery"
          v-model:sort-by="sortBy"
          v-model:sort-order="sortOrder"
          :videos="videos"
          :loading="videosLoading"
          :marking="markingVideos"
          :total="total"
          @send="sendToDownload"
          @batch-send="sendBatchToDownload"
          @mark-downloaded="markVideosDownloaded"
          @copy="copyLink"
          @open="openInBrowser($event.url)"
        />
      </n-flex>

      <n-flex v-else vertical justify="center" align="center" style="flex: 1">
        <n-empty :description="$t('channelArchive.selectChannelTip')" />
      </n-flex>
    </n-flex>

    <ChannelAddModal v-model:show="showAddModal" @success="handleChannelAdded" />
  </n-flex>
</template>

<style scoped lang="scss">
/* 撑满可用高度，左右两栏各自内部滚动，页面本身不滚动 */
.channel-archive-page {
  height: 100%;
  min-height: 0;
}

.archive-body {
  flex: 1;
  min-height: 0;
}
</style>
