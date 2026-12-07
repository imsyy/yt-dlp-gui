import type { VideoFormat } from "@/types";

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
