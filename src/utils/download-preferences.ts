import type { useSettingStore } from "@/stores/setting";

type SettingStore = ReturnType<typeof useSettingStore>;

const preferenceKeys = [
  "autoSelectSubtitles",
  "concurrentFragments",
  "defaultAudioConvertFormat",
  "defaultCustomArgs",
  "defaultDownloadMode",
  "defaultEmbedChapters",
  "defaultEmbedMetadata",
  "defaultEmbedSubs",
  "defaultEmbedThumbnail",
  "defaultExtractAudio",
  "defaultFfmpegArgs",
  "defaultLimitRate",
  "defaultNoMerge",
  "defaultRecodeFormat",
  "defaultRemuxFormat",
  "defaultSponsorblockRemove",
  "defaultWriteDescription",
  "defaultWriteThumbnail",
  "downloadDir",
  "filenamePrefix",
  "filenameSuffix",
  "locale",
  "noOverwrites",
  "outputTemplate",
  "playlistSubfolders",
  "preferredAudioCodec",
  "preferredVideoCodec",
  "proxy",
  "quickCustomArgs",
  "quickDownloadMode",
  "quickEmbedChapters",
  "quickEmbedMetadata",
  "quickEmbedThumbnail",
  "quickFfmpegArgs",
  "quickLimitRate",
  "quickMaxHeight",
  "quickNoMerge",
  "quickPreferredFps",
  "quickRecodeFormat",
  "quickRemuxFormat",
  "quickSponsorblockRemove",
  "quickWriteDescription",
  "quickWriteThumbnail",
  "standardMaxHeight",
  "titleRegex",
  "titleReplacement",
] as const satisfies readonly (keyof SettingStore)[];

export type DownloadPreferences = Pick<SettingStore, (typeof preferenceKeys)[number]>;

/** 在提交时固定本轮下载参数，不复制 Cookie 或持久化设备配置。 */
export const captureDownloadPreferences = (settings: DownloadPreferences): DownloadPreferences =>
  Object.fromEntries(preferenceKeys.map((key) => [key, settings[key]])) as DownloadPreferences;
