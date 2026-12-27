<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { NIcon } from "naive-ui";
import IconMdiDeleteOutline from "~icons/mdi/delete-outline";
import IconMdiOpenInNew from "~icons/mdi/open-in-new";
import type { ChannelRecord } from "@/types";
import type { DropdownOption, ScrollbarInst } from "naive-ui";
import type { Component } from "vue";

const { t } = useI18n();

const props = defineProps<{
  channels: ChannelRecord[];
  loading: boolean;
  activeId: string | null;
  hasCustomOrder: boolean;
  /** 正在日期校准的频道 ID（校准不写 syncStatus，单独透传） */
  enrichingIds?: string[];
}>();

/** 指定频道是否正在日期校准：校准期间同样禁用同步菜单，与主按钮行为对齐 */
const isEnriching = (channelId: string) => (props.enrichingIds ?? []).includes(channelId);

const emit = defineEmits<{
  (e: "select", channelId: string): void;
  (e: "open", channel: ChannelRecord): void;
  (e: "remove", channel: ChannelRecord): void;
  (e: "move", sourceId: string, targetId: string, before: boolean): void;
  (e: "resetOrder"): void;
}>();

/** 平台标识的展示名 */
const platformLabel: Record<string, string> = {
  youtube: "YouTube",
  bilibili: "Bilibili",
};

const platformOf = (platform: string) => platformLabel[platform] ?? platform;

/** 下拉菜单图标渲染 */
const menuIcon = (icon: Component) => () => h(NIcon, null, { default: () => h(icon) });

/** 频道操作菜单：同步统一走右侧详情区，这里只保留打开与删除 */
const menuOptions = computed<DropdownOption[]>(() => [
  {
    label: t("channelArchive.openInBrowser"),
    key: "open",
    icon: menuIcon(IconMdiOpenInNew),
  },
  { type: "divider", key: "divider" },
  {
    label: t("channelArchive.deleteChannel"),
    key: "remove",
    icon: menuIcon(IconMdiDeleteOutline),
  },
]);

const handleMenuSelect = (key: string, channel: ChannelRecord) => {
  if (key === "open") emit("open", channel);
  else if (key === "remove") emit("remove", channel);
};

// 使用指针事件，避免 Windows WebView 的系统文件拖放机制拦截内部排序。
const scrollbar = ref<ScrollbarInst | null>(null);
const scrollArea = ref<HTMLElement | null>(null);
const dragging = ref<{ id: string; pointerId: number } | null>(null);
const dropTarget = ref<{ id: string; before: boolean } | null>(null);
let pointer: { x: number; y: number } | null = null;
let scrollFrame = 0;

const clearDrag = () => {
  if (scrollFrame) cancelAnimationFrame(scrollFrame);
  scrollFrame = 0;
  dragging.value = null;
  dropTarget.value = null;
  pointer = null;
};

const updateDropTarget = () => {
  if (!pointer || !dragging.value) return;
  const row = document
    .elementFromPoint(pointer.x, pointer.y)
    ?.closest<HTMLElement>("[data-channel-id]");
  const id = row?.dataset.channelId;
  if (!row || !id || id === dragging.value.id || !scrollArea.value?.contains(row)) {
    dropTarget.value = null;
    return;
  }
  const rect = row.getBoundingClientRect();
  dropTarget.value = { id, before: pointer.y < rect.top + rect.height / 2 };
};

const updateDrag = () => {
  scrollFrame = 0;
  if (!dragging.value || !pointer || props.loading) return;
  updateDropTarget();

  const area = scrollArea.value?.getBoundingClientRect();
  if (!area || pointer.x < area.left || pointer.x > area.right) return;
  const edge = 28;
  const step =
    pointer.y >= area.top && pointer.y < area.top + edge
      ? -8
      : pointer.y <= area.bottom && pointer.y > area.bottom - edge
        ? 8
        : 0;
  if (step) {
    scrollbar.value?.scrollBy({ top: step });
    scrollFrame = requestAnimationFrame(updateDrag);
  }
};

const startDrag = (event: PointerEvent, id: string) => {
  if (props.loading || props.channels.length < 2 || event.button !== 0 || !event.isPrimary) return;
  clearDrag();
  (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
  dragging.value = { id, pointerId: event.pointerId };
};

const dragMove = (event: PointerEvent) => {
  if (dragging.value?.pointerId !== event.pointerId) return;
  pointer = { x: event.clientX, y: event.clientY };
  if (!scrollFrame) updateDrag();
};

const finishDrag = (event: PointerEvent) => {
  const drag = dragging.value;
  if (!drag || drag.pointerId !== event.pointerId) return;
  pointer = { x: event.clientX, y: event.clientY };
  if (!props.loading) updateDropTarget();
  const target = dropTarget.value;
  clearDrag();
  if (!props.loading && target) emit("move", drag.id, target.id, target.before);
};

const cancelDrag = (event: PointerEvent) => {
  if (dragging.value?.pointerId === event.pointerId) clearDrag();
};

const moveByKey = (event: KeyboardEvent, id: string) => {
  if (event.key === "Escape" && dragging.value) {
    clearDrag();
    return;
  }
  if (props.loading || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) return;
  event.preventDefault();
  event.stopPropagation();
  const before = event.key === "ArrowUp";
  const index = props.channels.findIndex((channel) => channel.id === id);
  const target = props.channels[index + (before ? -1 : 1)];
  if (index === -1 || !target) return;
  const handle = event.currentTarget as HTMLElement;
  emit("move", id, target.id, before);
  // 浏览器移动节点时可能丢失焦点。
  void nextTick(() => handle.focus());
};

watch(
  () => props.loading,
  (loading) => {
    if (loading) clearDrag();
  },
);
onUnmounted(clearDrag);
</script>

<template>
  <n-card size="small" :title="$t('channelArchive.channelList')" class="channel-list-card">
    <template #header-extra>
      <n-flex align="center" :size="4" :wrap="false">
        <n-button
          quaternary
          circle
          size="tiny"
          :disabled="!hasCustomOrder || loading"
          :title="$t('channelArchive.resetChannelOrder')"
          :aria-label="$t('channelArchive.resetChannelOrder')"
          @click="emit('resetOrder')"
        >
          <template #icon>
            <n-icon><icon-mdi-restore /></n-icon>
          </template>
        </n-button>
        <n-tag size="tiny" :bordered="false" round>{{ channels.length }}</n-tag>
      </n-flex>
    </template>

    <div ref="scrollArea" class="channel-scroll-area">
      <n-scrollbar ref="scrollbar">
        <n-spin :show="loading">
          <n-empty
            v-if="channels.length === 0"
            size="small"
            :description="$t('channelArchive.emptyChannels')"
          />

          <n-flex v-else vertical :size="6" class="channel-list">
            <n-flex
              v-for="channel in channels"
              :key="channel.id"
              align="center"
              :size="8"
              :wrap="false"
              class="channel-item"
              :data-channel-id="channel.id"
              :class="{
                'is-active': channel.id === activeId,
                'is-dragging': channel.id === dragging?.id,
                'drop-before': channel.id === dropTarget?.id && dropTarget.before,
                'drop-after': channel.id === dropTarget?.id && !dropTarget.before,
              }"
              @click="emit('select', channel.id)"
            >
              <n-button
                quaternary
                circle
                size="tiny"
                class="channel-drag-handle"
                :disabled="channels.length < 2 || loading"
                :aria-label="$t('channelArchive.reorderChannel', { name: channel.title })"
                :title="$t('channelArchive.reorderChannel', { name: channel.title })"
                @click.stop
                @pointerdown.stop="startDrag($event, channel.id)"
                @pointermove="dragMove"
                @pointerup="finishDrag"
                @pointercancel="cancelDrag"
                @lostpointercapture="cancelDrag"
                @keydown="moveByKey($event, channel.id)"
              >
                <template #icon>
                  <n-icon><icon-mdi-drag-vertical /></n-icon>
                </template>
              </n-button>

              <n-badge
                :show="channel.syncStatus === 'syncing' || isEnriching(channel.id)"
                dot
                type="warning"
                :offset="[-4, 4]"
                processing
              >
                <n-avatar round :size="30" :src="channel.avatar || undefined">
                  <template #fallback>
                    <n-icon :size="16"><icon-mdi-account-circle /></n-icon>
                  </template>
                </n-avatar>
              </n-badge>

              <n-flex vertical :size="0" class="channel-info" align="stretch">
                <n-ellipsis :tooltip="true" class="channel-name">
                  {{ channel.title }}
                </n-ellipsis>
                <n-ellipsis :tooltip="false" class="channel-meta">
                  {{ platformOf(channel.platform) }} ·
                  {{ $t("channelArchive.videoCount", { count: channel.videoCount }) }}
                </n-ellipsis>
              </n-flex>

              <n-dropdown
                trigger="click"
                :options="menuOptions"
                @select="(key: string) => handleMenuSelect(key, channel)"
              >
                <n-button quaternary circle size="tiny" @click.stop>
                  <template #icon>
                    <n-icon><icon-mdi-dots-vertical /></n-icon>
                  </template>
                </n-button>
              </n-dropdown>
            </n-flex>
          </n-flex>
        </n-spin>
      </n-scrollbar>
    </div>
  </n-card>
</template>

<style scoped lang="scss">
.channel-list-card {
  width: 260px;
  flex-shrink: 0;

  :deep(.n-card-content) {
    overflow: hidden;
    display: flex;
    flex-direction: column;
    padding: 0 8px 8px;
  }
}

.channel-scroll-area {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
  overflow: hidden;

  :deep(.n-scrollbar) {
    flex: 1;
    min-height: 0;
  }
}

.channel-item {
  flex: 0 0 auto;
  padding: 6px 8px;
  cursor: pointer;
  overflow: hidden;
  border-radius: 6px;
  transition: background-color 0.15s ease;

  &:hover,
  &.is-active {
    background-color: var(--n-action-color);
  }

  &.is-dragging {
    opacity: 0.5;
  }

  &.drop-before {
    box-shadow: inset 0 2px var(--n-text-color);
  }

  &.drop-after {
    box-shadow: inset 0 -2px var(--n-text-color);
  }
}

.channel-drag-handle {
  flex-shrink: 0;
  cursor: grab;
  touch-action: none;
  user-select: none;

  &:active {
    cursor: grabbing;
  }
}

.channel-info {
  flex: 1;
  min-width: 0;
}

.channel-name {
  font-size: 13px;
  line-height: normal;
}

.channel-meta {
  font-size: 12px;
}
</style>
