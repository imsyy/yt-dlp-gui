import type { PendingItem, VideoFormat } from "@/types";

export const VIDEO_QUALITY_OPTIONS = [2160, 1440, 1080, 720, 480, 360].map((height) => ({
  label: `${height}p`,
  value: height,
}));

export const getCodecKey = (codec?: string | null): string => {
  const normalized = codec?.toLowerCase() || "unknown";
  if (/^(avc1|avc3|h264)/.test(normalized)) return "h264";
  if (/^(hev1|hvc1|h265|hevc)/.test(normalized)) return "hevc";
  if (/^(av01|av1)/.test(normalized)) return "av1";
  if (/^(vp09|vp9)/.test(normalized)) return "vp9";
  if (/^vp8/.test(normalized)) return "vp8";
  if (/^(mp4a|aac)/.test(normalized)) return "aac";
  if (/^(opus)/.test(normalized)) return "opus";
  if (/^(vorbis)/.test(normalized)) return "vorbis";
  if (/^(mp3)/.test(normalized)) return "mp3";
  if (/^(ec-3|eac3)/.test(normalized)) return "eac3";
  if (/^(ac-3|ac3)/.test(normalized)) return "ac3";
  return normalized.split(".")[0] || "unknown";
};

/** 画质按短边计算；仅有高度时保守使用高度，未知高度不自动选择。 */
export const getVideoQualityResolution = (
  height?: number | null,
  width?: number | null,
): number | null => {
  if (height == null || !Number.isFinite(height) || height <= 0) return null;
  return width != null && Number.isFinite(width) && width > 0 ? Math.min(height, width) : height;
};

/** 先选择不超过画质上限的最高分辨率，再应用编码偏好。 */
export const selectVideoFormatWithinQuality = (
  formats: VideoFormat[],
  maxHeight: number,
  preferredCodec: string,
  preferredFps = 0,
): string => {
  const fpsMatches = (format: VideoFormat) =>
    preferredFps > 0 && format.fps != null && Math.round(format.fps) === preferredFps;
  let best: VideoFormat | undefined;
  let bestResolution = 0;
  for (const format of formats) {
    const resolution = getVideoQualityResolution(format.height, format.width);
    if (resolution == null || !(resolution <= maxHeight)) continue;
    if (
      !best ||
      resolution > bestResolution ||
      (resolution === bestResolution &&
        (Number(fpsMatches(format)) > Number(fpsMatches(best)) ||
          (fpsMatches(format) === fpsMatches(best) &&
            getCodecKey(format.vcodec) === preferredCodec &&
            getCodecKey(best.vcodec) !== preferredCodec)))
    ) {
      best = format;
      bestResolution = resolution;
    }
  }
  return best?.format_id ?? "";
};

/** Named templates rank quality consistently, whether or not a limit is set. */
export const selectTemplateVideoFormat = (
  formats: VideoFormat[],
  maxHeight: number,
  preferredCodec: string,
  preferredFps: number,
  hasSeparateAudio: boolean,
): string => {
  let best: VideoFormat | undefined;
  const positive = (value?: number | null): number =>
    value != null && Number.isFinite(value) && value > 0 ? value : 0;
  const rank = (format: VideoFormat) => {
    const silent = format.acodec === "none";
    const total = positive(format.tbr);
    const audio = positive(format.abr);
    // A muxed stream's total rate includes audio; do not compare it directly to video-only bitrate.
    const video = positive(format.vbr) || (silent ? total : audio ? positive(total - audio) : 0);
    return [
      getVideoQualityResolution(format.height, format.width) ?? 0,
      Number(preferredFps > 0 && Math.round(format.fps ?? 0) === preferredFps),
      Number(getCodecKey(format.vcodec) === preferredCodec),
      positive(format.fps),
      video,
      // At equal video quality, keep the independent audio preference when available.
      Number(silent === hasSeparateAudio),
      // Compare total rate and size only between formats of the same kind.
      video ? 0 : total,
      positive(format.filesize) || positive(format.filesize_approx),
    ];
  };
  for (const format of formats) {
    const resolution = getVideoQualityResolution(format.height, format.width);
    if (maxHeight > 0 && (resolution == null || resolution > maxHeight)) continue;
    if (!best) {
      best = format;
      continue;
    }
    const previous = rank(best);
    const difference = rank(format)
      .map((value, index) => value - previous[index])
      .find(Boolean);
    if (difference && difference > 0) best = format;
  }
  return best?.format_id ?? "";
};

/** 无匹配画质时不能回退到不受限制的自动下载；手动选择及纯音频下载仍然可用。 */
export const hasMissingStandardVideoSelection = (item: PendingItem): boolean =>
  Boolean(
    item.standardVideoQuality &&
    !item.isPlaylist &&
    item.downloadMode !== "audio" &&
    !item.extractAudio &&
    item.recodeFormat !== "m4a" &&
    (item.downloadMode === "video" || item.videoFormats.length || !item.audioFormats.length) &&
    (!item.selectedVideoFormat ||
      !item.videoFormats.some((format) => format.format_id === item.selectedVideoFormat)),
  );

const CODEC_LABELS: Record<string, string> = {
  h264: "H.264",
  hevc: "H.265 / HEVC",
  av1: "AV1",
  vp9: "VP9",
  vp8: "VP8",
  aac: "AAC",
  opus: "Opus",
  vorbis: "Vorbis",
  mp3: "MP3",
  eac3: "E-AC-3",
  ac3: "AC-3",
  unknown: "Unknown",
};

export const getCodecLabel = (codec?: string | null): string => {
  const key = getCodecKey(codec);
  return CODEC_LABELS[key] || key.toUpperCase();
};

const audioRoleRank = (format: VideoFormat): number => {
  const description = `${format.format_note || ""} ${format.format || ""}`.toLowerCase();
  if (description.includes("original")) return 3;
  if (description.includes("audio description") || description.includes("descriptive")) return -2;
  if (description.includes("dubbed") || description.includes("translated")) return -1;
  if (description.includes("default")) return 2;
  return 0;
};

const compareAudioLanguagePreference = (a: VideoFormat, b: VideoFormat): number => {
  if (a.language_preference != null && b.language_preference != null) {
    const preferenceDifference = b.language_preference - a.language_preference;
    if (preferenceDifference !== 0) return preferenceDifference;
  }

  return audioRoleRank(b) - audioRoleRank(a);
};

/** Rank languages and roles before DRC and bitrate. */
export const compareAudioFormats = (a: VideoFormat, b: VideoFormat): number => {
  const languageDifference = compareAudioLanguagePreference(a, b);
  if (languageDifference !== 0) return languageDifference;

  const aDrc = /\bdrc\b/i.test(a.format_note || "") ? 1 : 0;
  const bDrc = /\bdrc\b/i.test(b.format_note || "") ? 1 : 0;
  if (aDrc !== bDrc) return aDrc - bDrc;

  return (b.abr || b.tbr || 0) - (a.abr || a.tbr || 0);
};

/** Formats are already ranked by the analyzer. A codec preference must not change the language. */
export const selectPreferredAudioFormat = (
  formats: VideoFormat[],
  preferredCodec: string,
): string => {
  const first = formats[0];
  if (!first) return "";
  const language = first.language?.toLowerCase() || "";
  const preferred = formats.find(
    (format) =>
      getCodecKey(format.acodec) === preferredCodec &&
      (format.language?.toLowerCase() || "") === language &&
      compareAudioLanguagePreference(first, format) === 0,
  );
  return (preferred ?? first).format_id;
};
