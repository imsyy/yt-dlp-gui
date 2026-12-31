import { defineStore } from "pinia";
import { useSettingStore } from "@/stores/setting";
import type { DownloadPreferences } from "@/utils/download-preferences";
import {
  getCodecKey,
  selectPreferredAudioFormat,
  selectVideoFormatWithinQuality,
} from "@/utils/formats";
import { remapPlaylistSelection } from "@/utils/playlist";
import type {
  FetchedVideoData,
  PendingItem,
  ProcessingArgs,
  VideoFormat,
  VideoInfo,
} from "@/types";

const generateId = () => `pd_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;

const selectVideoFormat = (
  formats: VideoFormat[],
  preferredCodec: string,
  maxHeight?: number,
  preferredFps?: number,
): string => {
  const withinHeight = maxHeight
    ? formats.filter((format) => format.height != null && format.height <= maxHeight)
    : formats;
  const qualityCandidates = withinHeight.length ? withinHeight : formats;
  const fpsCandidates = preferredFps
    ? qualityCandidates.filter(
        (format) => format.fps != null && Math.round(format.fps) === preferredFps,
      )
    : [];
  const candidates = fpsCandidates.length ? fpsCandidates : qualityCandidates;
  return (
    candidates.find((format) => getCodecKey(format.vcodec) === preferredCodec)?.format_id ??
    candidates[0]?.format_id ??
    ""
  );
};

const selectSubtitleInAppLanguage = (info: VideoInfo, locale: string): string[] => {
  const full = locale.toLowerCase();
  const base = full.split("-")[0];
  for (const language of new Set([full, base])) {
    if (!language || language === "live_chat") continue;
    for (const [source, tracks] of [
      ["sub", info.subtitles],
      ["auto", info.automatic_captions],
    ] as const) {
      const match = Object.entries(tracks ?? {}).find(
        ([key, entries]) => key.toLowerCase() === language && entries.length > 0,
      );
      if (match) return [`${source}:${match[0]}`];
    }
  }
  return [];
};

/**
 * 根据解析后的视频元数据创建新的待下载任务配置对象
 *
 * @param data 解析完成的视频数据
 * @param quick 是否采用快速下载预设配置
 * @returns 初始化后的待下载项
 */
export const createPendingItem = (
  data: FetchedVideoData,
  quick = false,
  settingStore: DownloadPreferences = useSettingStore(),
): PendingItem => {
  const standardVideoQuality =
    !quick && !data.isPlaylist && settingStore.standardMaxHeight > 0
      ? {
          maxHeight: settingStore.standardMaxHeight,
          preferredCodec: settingStore.preferredVideoCodec,
          manualSelection: false,
        }
      : undefined;
  const defaultCustomArgs = quick
    ? settingStore.quickCustomArgs || settingStore.defaultCustomArgs
    : settingStore.defaultCustomArgs;
  const analysisCustomArgs = data.analysisCustomArgs ?? defaultCustomArgs;
  return {
    ...data,
    id: generateId(),
    createdAt: Date.now(),
    selectedPlaylistItems: data.isPlaylist
      ? data.playlistEntries.map((entry, i) => entry.playlist_index ?? i + 1)
      : [],
    downloadMode: quick ? settingStore.quickDownloadMode : settingStore.defaultDownloadMode,
    standardVideoQuality,
    selectedVideoFormat: standardVideoQuality
      ? selectVideoFormatWithinQuality(
          data.videoFormats,
          standardVideoQuality.maxHeight,
          standardVideoQuality.preferredCodec,
        )
      : selectVideoFormat(
          data.videoFormats,
          settingStore.preferredVideoCodec,
          quick ? settingStore.quickMaxHeight : undefined,
          quick ? settingStore.quickPreferredFps : undefined,
        ),
    // Raw audio IDs are per-entry. A playlist defaults to yt-dlp's own choice for each item.
    selectedAudioFormat: data.isPlaylist
      ? ""
      : selectPreferredAudioFormat(data.audioFormats, settingStore.preferredAudioCodec),
    startTime: null,
    endTime: null,
    forceKeyframesAtCuts: false,
    embedSubs: quick ? false : settingStore.defaultEmbedSubs,
    embedThumbnail: quick ? settingStore.quickEmbedThumbnail : settingStore.defaultEmbedThumbnail,
    writeThumbnail: quick ? settingStore.quickWriteThumbnail : settingStore.defaultWriteThumbnail,
    writeDescription: quick
      ? settingStore.quickWriteDescription
      : settingStore.defaultWriteDescription,
    embedMetadata: quick ? settingStore.quickEmbedMetadata : settingStore.defaultEmbedMetadata,
    embedChapters: quick ? settingStore.quickEmbedChapters : settingStore.defaultEmbedChapters,
    sponsorblockRemove: quick
      ? settingStore.quickSponsorblockRemove
      : settingStore.defaultSponsorblockRemove,
    extractAudio: quick ? false : settingStore.defaultExtractAudio,
    audioConvertFormat: quick ? "" : settingStore.defaultAudioConvertFormat,
    noMerge: quick ? settingStore.quickNoMerge : settingStore.defaultNoMerge,
    recodeFormat: quick ? settingStore.quickRecodeFormat : settingStore.defaultRecodeFormat,
    remuxFormat: quick ? settingStore.quickRemuxFormat : settingStore.defaultRemuxFormat,
    limitRate: quick ? settingStore.quickLimitRate : settingStore.defaultLimitRate,
    ffmpegArgs: quick ? settingStore.quickFfmpegArgs : settingStore.defaultFfmpegArgs,
    customArgs: analysisCustomArgs,
    analysisCustomArgs,
    titleRegex: settingStore.titleRegex,
    titleReplacement: settingStore.titleReplacement,
    selectedSubtitles:
      settingStore.autoSelectSubtitles &&
      !quick &&
      !data.isPlaylist &&
      settingStore.defaultDownloadMode !== "audio" &&
      !settingStore.defaultExtractAudio
        ? selectSubtitleInAppLanguage(data.videoInfo, settingStore.locale)
        : [],
    liveFromStart: data.videoInfo.is_live === true || data.videoInfo.live_status === "is_live",
  };
};

/**
 * 待下载任务配置队列 Store
 *
 * 负责在正式开始下载前暂存已解析的视频项、用户参数微调与多任务切换。
 */
export const usePendingStore = defineStore("pending", () => {
  const items = ref<PendingItem[]>([]);
  const activeId = ref<string>("");

  const activeItem = computed<PendingItem | null>(
    () => items.value.find((i) => i.id === activeId.value) ?? null,
  );

  /**
   * 将解析出的视频数据加入待下载项列表，并将其激活为当前编辑项
   *
   * @param data 解析出的视频数据
   * @returns 新增待下载项的唯一 ID
   */
  const add = (data: FetchedVideoData): string => {
    const item = createPendingItem(data);
    items.value.push(item);
    activeId.value = item.id;
    return item.id;
  };

  /**
   * 移除指定 ID 的待下载项，并自动激活临近项
   *
   * @param id 待删除项 ID
   */
  const remove = (id: string): void => {
    const idx = items.value.findIndex((i) => i.id === id);
    if (idx === -1) return;
    items.value.splice(idx, 1);
    if (activeId.value === id) {
      const next = items.value[idx] ?? items.value[idx - 1] ?? items.value[0];
      activeId.value = next ? next.id : "";
    }
  };

  /**
   * 刷新当前待下载项的元数据（重新解析后覆盖音视频流信息，保留用户已修改的选项）
   *
   * @param id 待下载项 ID
   * @param data 重新解析获得的视频数据
   * @returns 是否有原选中项目无法保留，需要用户确认
   */
  const refresh = (id: string, data: FetchedVideoData): boolean => {
    const item = items.value.find((i) => i.id === id);
    if (!item) return false;
    const wasPlaylist = item.isPlaylist;
    // An empty/failed playlist analysis can look like a single video.
    // Never turn a pending playlist into an unrelated single download.
    if (wasPlaylist && !data.isPlaylist) {
      item.playlistEntries = [];
      item.selectedPlaylistItems = [];
      return true;
    }
    const previousSelection = item.selectedPlaylistItems;
    const retainedSelection = remapPlaylistSelection(
      item.playlistEntries,
      data.playlistEntries,
      previousSelection,
    );
    const selectedVideo = item.selectedVideoFormat;
    const selectedAudio = item.selectedAudioFormat.split("+");
    item.url = data.url;
    item.videoInfo = data.videoInfo;
    item.videoFormats = data.videoFormats;
    item.audioFormats = data.audioFormats;
    item.isPlaylist = data.isPlaylist;
    item.playlistEntries = data.playlistEntries;
    item.playlistIncomplete = data.playlistIncomplete;
    item.playlistOverview = data.playlistOverview;
    const indices = data.playlistEntries.map((entry, i) => entry.playlist_index ?? i + 1);
    item.selectedPlaylistItems = data.isPlaylist ? (wasPlaylist ? retainedSelection : indices) : [];
    const retainedVideo = data.videoFormats.some((format) => format.format_id === selectedVideo);
    if (data.isPlaylist) item.standardVideoQuality = undefined;
    const quality = item.standardVideoQuality;
    if (quality) {
      if (!quality.manualSelection || !retainedVideo) {
        quality.manualSelection = false;
        item.selectedVideoFormat = selectVideoFormatWithinQuality(
          data.videoFormats,
          quality.maxHeight,
          quality.preferredCodec,
        );
      }
    } else {
      item.selectedVideoFormat = retainedVideo
        ? selectedVideo
        : (data.videoFormats[0]?.format_id ?? "");
    }
    const retainedAudio = selectedAudio.filter((id) =>
      data.audioFormats.some((format) => format.format_id === id),
    );
    item.selectedAudioFormat = retainedAudio.length
      ? retainedAudio.join("+")
      : data.isPlaylist
        ? ""
        : (data.audioFormats[0]?.format_id ?? "");
    return wasPlaylist && retainedSelection.length < previousSelection.length;
  };

  /** 将当前处理参数复制到已解析的待下载项，不影响已提交任务或默认设置。 */
  const applyProcessingArgsToAll = (args: ProcessingArgs): void => {
    for (const item of items.value) {
      item.ffmpegArgs = args.ffmpegArgs;
      item.customArgs = args.customArgs;
    }
  };

  /**
   * 清空全部待下载项
   */
  const clear = (): void => {
    items.value = [];
    activeId.value = "";
  };

  return {
    items,
    activeId,
    activeItem,
    add,
    remove,
    refresh,
    applyProcessingArgsToAll,
    clear,
  };
});
