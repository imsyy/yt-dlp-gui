export type ToolSource = "managed" | "system" | "local" | "custom";
export type YtdlpChannel = "stable" | "nightly" | "master";
export type HomeMode = "standard" | "batch";
export type HomeDownloadBehavior = "pending" | "quick";

export interface CliOpenRequest {
  url: string | null;
  cookieFile: string | null;
  downloadDir: string | null;
}

export interface BrowserExtensionImport {
  url: string;
  urls?: string[];
  mode?: HomeMode;
  requestId: string;
  cookieFile: string | null;
  cookieCount: number;
}

export interface ToolStatus {
  installed: boolean;
  runnable: boolean;
  version: string;
  path: string;
  source: ToolSource;
  isManaged: boolean;
  canUpdate: boolean;
  error?: string | null;
}

export interface ToolUpdateCheck {
  updateAvailable: boolean;
  currentVersion: string;
  latestVersion: string;
  nativeArchitectureUpgrade: boolean;
}

export type YtdlpStatus = ToolStatus;
export type DenoStatus = ToolStatus;
export type FfmpegStatus = ToolStatus;

export interface ToolOperationProgress {
  tool: "yt-dlp" | "deno" | "ffmpeg";
  operation: "install" | "update";
  stage: "downloading" | "installing" | "updating" | "complete";
  percent: number | null;
}

export interface DownloadProgress {
  percent: number;
  downloaded: number;
  total: number;
}

export interface VideoFormat {
  format_id: string;
  format?: string;
  ext: string;
  resolution: string;
  height: number | null;
  width: number | null;
  fps: number | null;
  vcodec: string;
  acodec: string;
  filesize: number | null;
  filesize_approx: number | null;
  format_note: string;
  language?: string;
  /** yt-dlp 提取器计算的语言优先级，数值越高越优先。 */
  language_preference?: number | null;
  audio_channels?: number | null;
  dynamic_range?: string | null;
  tbr: number | null;
  vbr?: number | null;
  abr: number | null;
}

/** 规范化的视频流规格（字段固定，结构严谨，消除展示跳变） */
export interface NormalizedVideoFormat {
  formatId: string;
  container: string;
  resolutionLabel: string;
  height: number;
  width: number;
  fps: number;
  fpsLabel: string;
  codec: string;
  codecKey: string;
  dynamicRange: string;
  filesize: number;
  filesizeLabel: string;
  isEstimatedSize: boolean;
  bitrate: number;
  raw: VideoFormat;
}

/** 规范化的音频流规格（语言、角色、声道统一） */
export interface NormalizedAudioFormat {
  formatId: string;
  container: string;
  codec: string;
  codecKey: string;
  channels: number;
  channelsLabel: string;
  language: string;
  languageLabel: string;
  role: "original" | "dubbed" | "descriptive" | "default" | "unknown";
  roleLabel: string;
  bitrate: number;
  bitrateLabel: string;
  filesize: number;
  filesizeLabel: string;
  isEstimatedSize: boolean;
  raw: VideoFormat;
}

/** 规范化的下载进度指标 */
export interface NormalizedProgressMetrics {
  percent: number;
  speed: string;
  eta: string;
  downloaded: string;
  total: string;
  status:
    | "queued"
    | "preparing"
    | "downloading"
    | "postprocessing"
    | "completed"
    | "error"
    | "cancelled";
}

/** 可保存和复制到下载任务的两个附加参数。 */
export interface ProcessingArgs {
  ffmpegArgs: string;
  customArgs: string;
}

export interface ProcessingPreset extends ProcessingArgs {
  name: string;
}

/** Named quick download options. Authentication and network settings remain global. */
export interface QuickPresetOptions {
  downloadDir: string;
  outputTemplate: string;
  filenamePrefix: string;
  filenameSuffix: string;
  preferredVideoCodec: string;
  preferredAudioCodec: string;
  quickDownloadMode: "default" | "video" | "audio";
  quickMaxHeight: number;
  quickPreferredFps: number;
  quickEmbedThumbnail: boolean;
  quickWriteThumbnail: boolean;
  quickWriteDescription: boolean;
  quickEmbedMetadata: boolean;
  quickEmbedChapters: boolean;
  quickSponsorblockRemove: boolean;
  quickNoMerge: boolean;
  quickRecodeFormat: string;
  quickRemuxFormat: string;
  quickLimitRate: string;
  quickFfmpegArgs: string;
  quickCustomArgs: string;
  audioConvertFormat: string;
  audioQuality: string;
  subtitleMode: "none" | "app" | "embed";
}

export interface QuickPreset {
  id: string;
  name: string;
  options: QuickPresetOptions;
}

export interface ExtraOptions {
  embedSubs: boolean;
  embedThumbnail: boolean;
  writeThumbnail: boolean;
  writeDescription: boolean;
  embedMetadata: boolean;
  embedChapters: boolean;
  sponsorblockRemove: boolean;
  extractAudio: boolean;
  audioConvertFormat: string;
  noMerge: boolean;
  recodeFormat: string;
  remuxFormat: string;
  limitRate: string;
  ffmpegArgs: string;
  customArgs: string;
}

export interface DownloadTaskParams {
  url: string;
  downloadDir: string;
  downloadMode: string;
  videoFormat: string | null;
  videoHasAudio?: boolean;
  /** Named recipe: maximum source resolution, persisted with the task. */
  maxVideoResolution?: number;
  strictVideoOnly?: boolean;
  audioFormat: string | null;
  cookieFile: string | null;
  cookieBrowser: string | null;
  proxy: string | null;
  outputTemplate: string | null;
  concurrentFragments: number | null;
  noOverwrites: boolean;
  embedSubs: boolean;
  embedThumbnail: boolean;
  writeThumbnail: boolean;
  writeDescription: boolean;
  embedMetadata: boolean;
  embedChapters: boolean;
  sponsorblockRemove: boolean;
  extractAudio: boolean;
  audioConvertFormat: string | null;
  audioQuality?: string | null;
  noMerge: boolean;
  recodeFormat: string | null;
  remuxFormat: string | null;
  limitRate: string | null;
  ffmpegArgs: string | null;
  customArgs: string | null;
  titleRegex?: string | null;
  titleReplacement?: string | null;
  subtitles: string[];
  startTime: number | null;
  endTime: number | null;
  forceKeyframesAtCuts?: boolean;
  noPlaylist: boolean;
  playlistItems: string | null;
  /** 从开始下载直播流 */
  liveFromStart: boolean;
}

export interface DownloadTask {
  id: string;
  url: string;
  title: string;
  thumbnail: string;
  formatLabel: string;
  status:
    | "preparing"
    | "queued"
    | "downloading"
    | "postprocessing"
    | "completed"
    | "error"
    | "cancelled";
  percent: number;
  speed: string;
  eta: string;
  downloaded: string;
  total: string;
  fileSizeBytes?: number;
  logs: string[];
  error?: string;
  outputFile?: string;
  createdAt: number;
  params: DownloadTaskParams;
}

export interface FetchedVideoData {
  /** 解析时实际使用的自定义参数，与待下载项的处理参数分开。 */
  analysisCustomArgs?: string;
  playlistIncomplete?: boolean;
  playlistOverview?: boolean;
  url: string;
  videoInfo: VideoInfo;
  videoFormats: VideoFormat[];
  audioFormats: VideoFormat[];
  isPlaylist: boolean;
  playlistEntries: PlaylistEntry[];
}

export interface PendingItem extends FetchedVideoData {
  analysisCustomArgs: string;
  titleRegex: string;
  titleReplacement: string;
  id: string;
  createdAt: number;
  selectedPlaylistItems: number[];
  /** 单视频标准下载的画质偏好快照，仅用于待下载项。 */
  standardVideoQuality?: {
    maxHeight: number;
    preferredCodec: string;
    manualSelection: boolean;
  };
  maxVideoResolution?: number;
  strictVideoOnly?: boolean;
  downloadMode: "default" | "video" | "audio";
  selectedVideoFormat: string;
  selectedAudioFormat: string;
  startTime: number | null;
  endTime: number | null;
  forceKeyframesAtCuts?: boolean;
  embedSubs: boolean;
  embedThumbnail: boolean;
  writeThumbnail: boolean;
  writeDescription: boolean;
  embedMetadata: boolean;
  embedChapters: boolean;
  sponsorblockRemove: boolean;
  extractAudio: boolean;
  audioConvertFormat: string;
  audioQuality?: string;
  noMerge: boolean;
  recodeFormat: string;
  remuxFormat: string;
  limitRate: string;
  ffmpegArgs: string;
  customArgs: string;
  selectedSubtitles: string[];
  /** 是否从开始下载直播流（--live-from-start） */
  liveFromStart: boolean;
}

export interface PlaylistEntry {
  _type?: string;
  ie_key?: string;
  extractor_key?: string;
  webpage_url?: string;
  selectionKey?: string;
  playlist_index?: number | null;
  id: string;
  title: string;
  duration: number | null;
  url: string;
  thumbnail?: string;
  formats?: VideoFormat[];
  subtitles?: Record<string, { ext: string; url: string; name?: string }[]>;
  automatic_captions?: Record<string, { ext: string; url: string; name?: string }[]>;
}

export interface ThumbnailInfo {
  url: string;
  height?: number;
  width?: number;
  resolution?: string;
  id?: string;
}

export interface VideoInfo {
  title: string;
  thumbnail: string;
  thumbnails?: ThumbnailInfo[];
  duration: number;
  uploader: string;
  view_count: number;
  upload_date: string;
  description: string;
  formats: VideoFormat[];
  subtitles: Record<string, { ext: string; url: string; name?: string }[]>;
  automatic_captions: Record<string, { ext: string; url: string; name?: string }[]>;
  /** yt-dlp 直播状态: "not_live" | "is_live" | "is_upcoming" | "was_live" | "post_live" */
  live_status?: string;
  /** 是否为直播流（yt-dlp 布尔字段） */
  is_live?: boolean;
  /** Playlist fields — present when the URL is a playlist */
  _type?: string;
  entries?: Array<PlaylistEntry | null>;
  requested_entries?: number[];
  playlist_count?: number;
}

export interface Chapter {
  title: string;
  start_time: number;
  end_time: number;
}

export interface ChaptersInfo {
  title: string;
  duration: number | null;
  chapters: Chapter[];
}

export interface VideoComment {
  id: string;
  parent: string;
  author: string;
  author_id: string;
  text: string;
  timestamp: number;
  like_count: number;
  is_favorited: boolean;
  author_is_uploader: boolean;
}

export interface CommentsInfo {
  title: string;
  comment_count: number | null;
  comments: VideoComment[];
}

export interface LiveChatMessage {
  idx: number;
  time: string;
  timestamp_usec: number;
  author: string;
  channel_id: string;
  message: string;
  msg_type: string;
  amount: string;
}

export interface SubtitleTrack {
  ext: string;
  url: string;
  name?: string;
}

export interface SubtitleInfo {
  title: string;
  subtitles: Record<string, SubtitleTrack[]>;
  automatic_captions: Record<string, SubtitleTrack[]>;
}

export interface ChannelRecord {
  id: string;
  url: string;
  title: string;
  uploader: string;
  uploaderId: string;
  avatar: string;
  banner: string;
  description: string;
  platform: string;
  subscriberCount: number | null;
  videoCount: number;
  lastSyncedAt: number | null;
  syncStatus: "idle" | "syncing" | "error";
  syncError: string | null;
  createdAt: number;
}

export interface ChannelVideoRecord {
  id: string;
  channelId: string;
  videoId: string;
  url: string;
  title: string;
  thumbnail: string;
  duration: number | null;
  viewCount: number | null;
  publishedAt: number | null;
  /** 发布日期精度：approx=列表近似值，exact=详情校准值 */
  publishedAccuracy: "approx" | "exact";
  contentType: "video" | "short" | "stream";
  createdAt: number;
  /** 用户手动下载标记 */
  manuallyDownloaded: boolean;
}

export interface ChannelVideosQuery {
  channelId: string;
  contentType?: string;
  query?: string;
  sortBy?: "published_at" | "view_count" | "duration";
  sortOrder?: "asc" | "desc";
  page: number;
  pageSize: number;
}

export interface ChannelVideosPage {
  items: ChannelVideoRecord[];
  total: number;
  page: number;
  pageSize: number;
}

export interface ChannelSyncProgressPayload {
  channelId: string;
  status: "syncing" | "completed" | "error" | "cancelled";
  totalSynced: number;
  newSynced: number;
  currentTab?: string | null;
  message?: string | null;
}

export interface ChannelEnrichProgressPayload {
  channelId: string;
  status: "enriching" | "completed" | "error" | "cancelled";
  total: number;
  done: number;
  fixed: number;
  message?: string | null;
}

export interface MediaProbeInfo {
  path: string;
  fileSize: number;
  duration: number | null;
  width: number | null;
  height: number | null;
  fps: number | null;
  videoCodec: string | null;
  audioCodec: string | null;
  hasAudio: boolean;
  bitRate: number | null;
}

export interface VideoCompressResult {
  inputPath: string;
  outputPath: string;
  inputSize: number;
  outputSize: number;
  duration: number | null;
  elapsedMs: number;
}

export interface HwAccelOption {
  id: "nvenc" | "qsv" | "amf" | "videotoolbox";
  label: string;
}

export interface AvailableVideoEncoders {
  hwAccels: HwAccelOption[];
  encoders: string[];
}
