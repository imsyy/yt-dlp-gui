import type {
  NormalizedAudioFormat,
  NormalizedVideoFormat,
  PendingItem,
  VideoFormat,
} from "@/types";
import { getCodecKey, getCodecLabel, getVideoQualityResolution } from "./formats.ts";

/** 格式化文件大小为可读字符串（B / KB / MB / GB） */
export const formatFileSize = (bytes: number): string => {
  if (!bytes || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let size = bytes;
  let i = 0;
  while (size >= 1024 && i < units.length - 1) {
    size /= 1024;
    i++;
  }
  return `${size.toFixed(1)} ${units[i]}`;
};

/**
 * 提取 yt-dlp 提供的文件大小。
 * 严格基于 yt-dlp 数据源：确切大小 (filesize) > 官方预估 (filesize_approx)。
 * 若源站未提供，返回 0，显示端统一呈现标准占位符 "—"，不进行人工主观猜测推算。
 */
export const resolveFileSize = (format: VideoFormat): { size: number; isEstimated: boolean } => {
  if (typeof format.filesize === "number" && format.filesize > 0) {
    return { size: format.filesize, isEstimated: false };
  }
  if (typeof format.filesize_approx === "number" && format.filesize_approx > 0) {
    return { size: format.filesize_approx, isEstimated: true };
  }
  return { size: 0, isEstimated: false };
};

export const estimateFileSize = (
  format: VideoFormat,
  _duration?: number | null,
): { size: number; isEstimated: boolean } => resolveFileSize(format);

/**
 * Format the size of explicitly selected source streams. A pending task may
 * have automatic stream selection or multiple playlist entries; their total
 * size cannot be inferred from just the available format metadata.
 */
export const formatPendingSize = (item: PendingItem): string | null => {
  if (
    // Custom arguments run after the GUI selection and may override it.
    item.customArgs?.trim() ||
    item.isPlaylist ||
    item.videoInfo.is_live ||
    item.videoInfo.live_status === "is_live" ||
    item.liveFromStart ||
    (item.startTime ?? 0) > 0 ||
    item.endTime != null
  ) {
    return null;
  }

  const audioIds = item.selectedAudioFormat.split("+").filter(Boolean);
  const selectedVideo = item.videoFormats.find((f) => f.format_id === item.selectedVideoFormat);
  const selectedFormats: Array<VideoFormat | undefined> = [];
  if (item.extractAudio || item.recodeFormat === "m4a" || item.downloadMode === "audio") {
    // The launcher selects only the first audio track in audio extraction mode.
    selectedFormats.push(item.audioFormats.find((f) => f.format_id === audioIds[0]));
  } else if (item.downloadMode === "video") {
    selectedFormats.push(selectedVideo);
  } else {
    if (item.selectedVideoFormat) {
      // A video-only stream with automatic audio is not the whole download.
      if (
        !audioIds.length &&
        !item.noMerge &&
        (!selectedVideo?.acodec || selectedVideo.acodec === "none")
      ) {
        return null;
      }
      selectedFormats.push(selectedVideo);
    }
    selectedFormats.push(
      ...audioIds.map((id) => item.audioFormats.find((f) => f.format_id === id)),
    );
  }

  let total = 0;
  let isEstimated = false;
  for (const format of selectedFormats) {
    if (!format) return null;
    const { size, isEstimated: approximate } = resolveFileSize(format);
    if (!Number.isFinite(size) || size <= 0) return null;
    total += size;
    isEstimated ||= approximate;
  }

  if (!Number.isFinite(total) || total <= 0) return null;
  return `${isEstimated ? "~" : ""}${formatFileSize(total)}`;
};

export type NormalizerTranslator = (key: string, params?: Record<string, unknown>) => string;

export interface FormatNormalizerContext {
  t?: NormalizerTranslator;
  locale?: string;
}

const displayNamesCache = new Map<string, Intl.DisplayNames | null>();

const getLanguageDisplayNames = (locale: string): Intl.DisplayNames | null => {
  if (displayNamesCache.has(locale)) return displayNamesCache.get(locale) ?? null;
  let instance: Intl.DisplayNames | null;
  try {
    instance = new Intl.DisplayNames([locale], { type: "language" });
  } catch {
    instance = null;
  }
  displayNamesCache.set(locale, instance);
  return instance;
};

/**
 * 格式化分辨率描述
 */
export const formatResolutionLabel = (
  height?: number | null,
  width?: number | null,
  unknownLabel = "Unknown resolution",
): string => {
  const resolution = getVideoQualityResolution(height, width);
  if (resolution == null) return unknownLabel;
  if (resolution !== height) return `${width}×${height}`;
  if (resolution >= 4320) return `8K (${resolution}p)`;
  if (resolution >= 2160) return `4K (${resolution}p)`;
  if (resolution >= 1440) return `2K (${resolution}p)`;
  if (resolution >= 1080) return `1080p`;
  if (resolution >= 720) return `720p`;
  if (resolution >= 480) return `480p`;
  if (resolution >= 360) return `360p`;
  return `${resolution}p`;
};

/**
 * 格式化帧率描述
 */
export const formatFpsLabel = (fps?: number | null): string => {
  if (!fps || fps <= 0) return "";
  return `${Math.round(fps)}fps`;
};

export const formatLanguageLabel = (languageCode?: string, locale = "en-US"): string => {
  if (!languageCode) return "";
  const trimmed = languageCode.trim();
  if (!trimmed || trimmed.toLowerCase() === "und") return "";

  const displayNames = getLanguageDisplayNames(locale);
  if (displayNames) {
    try {
      const resolved = displayNames.of(trimmed);
      if (resolved && resolved.toLowerCase() !== trimmed.toLowerCase() && resolved !== "root") {
        return resolved.charAt(0).toLocaleUpperCase(locale) + resolved.slice(1);
      }
    } catch {
      // Fallback to raw uppercase code for non-BCP47 tags from extractors.
    }
  }
  return trimmed.toUpperCase();
};

/**
 * 提取音频轨道角色
 */
export const detectAudioRole = (
  format: VideoFormat,
  t?: NormalizerTranslator,
): { role: "original" | "dubbed" | "descriptive" | "default" | "unknown"; label: string } => {
  const desc = `${format.format_note || ""} ${format.format || ""}`.toLowerCase();
  if (desc.includes("original")) {
    return { role: "original", label: t ? t("detail.audioRole.original") : "Original" };
  }
  if (desc.includes("dubbed") || desc.includes("translated")) {
    return { role: "dubbed", label: t ? t("detail.audioRole.dubbed") : "Dubbed" };
  }
  if (desc.includes("audio description") || desc.includes("descriptive")) {
    return {
      role: "descriptive",
      label: t ? t("detail.audioRole.descriptive") : "Audio Description",
    };
  }
  if (desc.includes("default")) {
    return { role: "default", label: t ? t("detail.audioRole.default") : "Default" };
  }
  return { role: "unknown", label: "" };
};

/**
 * 规范化单个视频格式对象
 */
export const normalizeVideoFormat = (
  format: VideoFormat,
  duration?: number | null,
  context?: FormatNormalizerContext,
): NormalizedVideoFormat => {
  const { size, isEstimated } = estimateFileSize(format, duration);
  const codecKey = getCodecKey(format.vcodec);
  const codec =
    codecKey === "unknown" && context?.t
      ? context.t("common.unknown")
      : getCodecLabel(format.vcodec);
  const height = format.height || 0;
  const width = format.width || 0;
  const fps = format.fps ? Math.round(format.fps) : 0;
  const fpsLabel = formatFpsLabel(fps);
  const resolutionLabel = formatResolutionLabel(
    height,
    width,
    context?.t ? context.t("detail.unknownResolution") : undefined,
  );
  const dynamicRange = format.dynamic_range || "";
  const container = (format.ext || "mp4").toUpperCase();
  const bitrate = format.vbr || format.tbr || 0;

  const filesizeLabel =
    size > 0 ? (isEstimated ? `~${formatFileSize(size)}` : formatFileSize(size)) : "—";

  return {
    formatId: format.format_id,
    container,
    resolutionLabel,
    height,
    width,
    fps,
    fpsLabel,
    codec,
    codecKey,
    dynamicRange,
    filesize: size,
    filesizeLabel,
    isEstimatedSize: isEstimated,
    bitrate,
    raw: format,
  };
};

/**
 * 规范化单个音频格式对象
 */
export const normalizeAudioFormat = (
  format: VideoFormat,
  duration?: number | null,
  context?: FormatNormalizerContext,
): NormalizedAudioFormat => {
  const { size, isEstimated } = estimateFileSize(format, duration);
  const codecKey = getCodecKey(format.acodec);
  const codec =
    codecKey === "unknown" && context?.t
      ? context.t("common.unknown")
      : getCodecLabel(format.acodec);
  const container = (format.ext || "m4a").toUpperCase();
  const channels = format.audio_channels || 2;
  const t = context?.t;
  const channelsLabel =
    channels === 1
      ? t
        ? t("detail.audioChannels.mono")
        : "Mono"
      : channels === 2
        ? t
          ? t("detail.audioChannels.stereo")
          : "Stereo"
        : t
          ? t("detail.audioChannels.multi", { count: channels })
          : `${channels}ch`;
  const language = format.language || "";
  const languageLabel = formatLanguageLabel(language, context?.locale);
  const { role, label: roleLabel } = detectAudioRole(format, t);
  const bitrate = format.abr || format.tbr || 0;
  const bitrateLabel = bitrate > 0 ? `${Math.round(bitrate)} kbps` : "";
  const filesizeLabel =
    size > 0 ? (isEstimated ? `~${formatFileSize(size)}` : formatFileSize(size)) : "—";

  return {
    formatId: format.format_id,
    container,
    codec,
    codecKey,
    channels,
    channelsLabel,
    language,
    languageLabel,
    role,
    roleLabel,
    bitrate,
    bitrateLabel,
    filesize: size,
    filesizeLabel,
    isEstimatedSize: isEstimated,
    raw: format,
  };
};

/**
 * 规范化视频流对比排序
 * 规则：
 * 1. 分辨率高度 (height) 降序
 * 2. 帧率 (fps) 降序 (60fps > 30fps，解决 Issue #45)
 * 3. 码率降序 (高质量优先)
 * 4. 文件大小降序
 */
export const compareVideoFormats = (a: VideoFormat, b: VideoFormat): number => {
  const hDiff = (b.height || 0) - (a.height || 0);
  if (hDiff !== 0) return hDiff;

  const fpsDiff = (b.fps || 0) - (a.fps || 0);
  if (fpsDiff !== 0) return fpsDiff;

  const brA = a.vbr || a.tbr || 0;
  const brB = b.vbr || b.tbr || 0;
  if (brB !== brA) return brB - brA;

  const sizeA = a.filesize || a.filesize_approx || 0;
  const sizeB = b.filesize || b.filesize_approx || 0;
  return sizeB - sizeA;
};
