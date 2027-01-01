import type { QuickPresetOptions } from "@/types";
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

export type DownloadPreferences = Pick<SettingStore, (typeof preferenceKeys)[number]> & {
  recipe?: Pick<QuickPresetOptions, "audioConvertFormat" | "audioQuality" | "subtitleMode">;
};

const recipeKeys = [
  "downloadDir",
  "outputTemplate",
  "filenamePrefix",
  "filenameSuffix",
  "preferredVideoCodec",
  "preferredAudioCodec",
  "quickDownloadMode",
  "quickMaxHeight",
  "quickPreferredFps",
  "quickEmbedThumbnail",
  "quickWriteThumbnail",
  "quickWriteDescription",
  "quickEmbedMetadata",
  "quickEmbedChapters",
  "quickSponsorblockRemove",
  "quickNoMerge",
  "quickRecodeFormat",
  "quickRemuxFormat",
  "quickLimitRate",
  "quickFfmpegArgs",
  "quickCustomArgs",
] as const satisfies readonly (keyof QuickPresetOptions & keyof SettingStore)[];

export const createQuickPresetOptions = (
  settings: Pick<SettingStore, (typeof recipeKeys)[number]>,
): QuickPresetOptions => ({
  ...(Object.fromEntries(recipeKeys.map((key) => [key, settings[key]])) as Pick<
    QuickPresetOptions,
    (typeof recipeKeys)[number]
  >),
  audioConvertFormat: "",
  audioQuality: "",
  subtitleMode: "none",
});

/** 在提交时固定本轮下载参数，不复制 Cookie 或持久化设备配置。 */
export const captureDownloadPreferences = (
  settings: DownloadPreferences,
  recipe?: QuickPresetOptions,
): DownloadPreferences => {
  const snapshot: DownloadPreferences = Object.fromEntries(
    preferenceKeys.map((key) => [key, settings[key]]),
  ) as Pick<SettingStore, (typeof preferenceKeys)[number]>;
  if (!recipe) return snapshot;
  for (const key of recipeKeys) Object.assign(snapshot, { [key]: recipe[key] });
  snapshot.recipe = {
    audioConvertFormat: recipe.audioConvertFormat,
    audioQuality: recipe.audioQuality,
    subtitleMode: recipe.subtitleMode,
  };
  return snapshot;
};

/** Recipe download arguments do not change metadata analysis. */
export const quickAnalysisArgs = (preferences: DownloadPreferences): string =>
  preferences.recipe
    ? preferences.defaultCustomArgs
    : preferences.quickCustomArgs || preferences.defaultCustomArgs;
