//! 视频压缩 / 压制工具任务实现。

use super::ffmpeg_common::{probe_media, run_ffmpeg_with_progress};
use crate::db::{self, tool_tasks};
use crate::utils;
use serde::Serialize;
use serde_json::Value;
use std::path::Path;
use std::time::Instant;
use tauri::{AppHandle, Emitter, Manager};

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct VideoCompressResult {
    pub input_path: String,
    pub output_path: String,
    pub input_size: u64,
    pub output_size: u64,
    pub duration: Option<f64>,
    pub elapsed_ms: u64,
}

#[derive(Debug, Clone)]
pub(super) struct CompressOptions {
    pub output_path: String,
    pub container: String,
    pub video_codec: String,
    pub rate_control: String,
    pub crf: u8,
    pub video_bitrate_kbps: u32,
    pub max_bitrate_kbps: Option<u32>,
    pub preset: String,
    pub resolution: String,
    pub fps: Option<u32>,
    pub pix_fmt: String,
    pub tune: Option<String>,
    pub audio_mode: String,
    pub extra_args: Vec<String>,
}

impl CompressOptions {
    fn from_params(params: &Value) -> Result<Self, String> {
        let output_path = params
            .get("outputPath")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .ok_or_else(|| "err_output_path_required".to_string())?
            .to_owned();

        let container = params
            .get("container")
            .and_then(Value::as_str)
            .unwrap_or("mp4")
            .to_lowercase();
        let video_codec = params
            .get("videoCodec")
            .and_then(Value::as_str)
            .unwrap_or("libx264")
            .to_owned();
        let rate_control = params
            .get("rateControl")
            .and_then(Value::as_str)
            .unwrap_or("crf")
            .to_owned();
        let crf = params
            .get("crf")
            .and_then(Value::as_u64)
            .unwrap_or(23)
            .clamp(15, 35) as u8;
        let video_bitrate_kbps = params
            .get("videoBitrateKbps")
            .and_then(Value::as_u64)
            .unwrap_or(2500)
            .clamp(100, 100_000) as u32;
        let max_bitrate_kbps = params
            .get("maxBitrateKbps")
            .and_then(Value::as_u64)
            .filter(|v| *v > 0)
            .map(|v| v.clamp(100, 200_000) as u32);
        let preset = params
            .get("preset")
            .and_then(Value::as_str)
            .unwrap_or("medium")
            .to_owned();
        let resolution = params
            .get("resolution")
            .and_then(Value::as_str)
            .unwrap_or("original")
            .to_owned();
        let fps = params
            .get("fps")
            .and_then(Value::as_u64)
            .filter(|v| *v > 0)
            .map(|v| v.clamp(1, 240) as u32);
        let pix_fmt = match params.get("pixFmt").and_then(Value::as_str) {
            Some("yuv420p10le") => "yuv420p10le".to_string(),
            _ => "yuv420p".to_string(),
        };
        let tune = params
            .get("tune")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty() && *s != "none")
            .map(str::to_owned);
        let audio_mode = params
            .get("audioMode")
            .and_then(Value::as_str)
            .unwrap_or("aac_128")
            .to_owned();
        let extra_args_raw = params
            .get("extraArgs")
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim();
        let extra_args = if extra_args_raw.is_empty() {
            Vec::new()
        } else {
            utils::split_command_line_args(extra_args_raw)?
        };

        Ok(Self {
            output_path,
            container,
            video_codec,
            rate_control,
            crf,
            video_bitrate_kbps,
            max_bitrate_kbps,
            preset,
            resolution,
            fps,
            pix_fmt,
            tune,
            audio_mode,
            extra_args,
        })
    }
}

fn map_nvenc_preset(preset: &str) -> &'static str {
    match preset {
        "ultrafast" => "p1",
        "fast" => "p3",
        "slow" => "p7",
        _ => "p5",
    }
}

fn map_qsv_preset(preset: &str) -> &'static str {
    match preset {
        "ultrafast" => "veryfast",
        "fast" => "fast",
        "slow" => "slow",
        _ => "medium",
    }
}

fn map_amf_quality(preset: &str) -> &'static str {
    match preset {
        "ultrafast" | "fast" => "speed",
        "slow" => "quality",
        _ => "balanced",
    }
}

fn is_hevc_codec(codec: &str) -> bool {
    codec == "libx265" || codec.starts_with("hevc_")
}

pub(super) fn build_compress_args(
    input_path: &str,
    opts: &CompressOptions,
    has_audio: bool,
    output_path: &str,
) -> Vec<String> {
    let mut args = vec!["-y".to_string(), "-i".to_string(), input_path.to_string()];

    // 统一保证宽高为偶数，避免 yuv420p 编码时因奇数分辨率报错
    let mut vf_parts = vec![match opts.resolution.as_str() {
        "1080p" => "scale=-2:'min(1080,ih)':flags=lanczos,scale=trunc(iw/2)*2:trunc(ih/2)*2",
        "720p" => "scale=-2:'min(720,ih)':flags=lanczos,scale=trunc(iw/2)*2:trunc(ih/2)*2",
        "480p" => "scale=-2:'min(480,ih)':flags=lanczos,scale=trunc(iw/2)*2:trunc(ih/2)*2",
        _ => "scale=trunc(iw/2)*2:trunc(ih/2)*2",
    }
    .to_string()];
    if let Some(fps) = opts.fps {
        vf_parts.push(format!("fps={}", fps));
    }
    args.push("-vf".to_string());
    args.push(vf_parts.join(","));

    let codec = opts.video_codec.as_str();
    let use_vbr = opts.rate_control == "vbr";
    let bitrate_str = format!("{}k", opts.video_bitrate_kbps);

    match codec {
        "libx264" | "libx265" => {
            args.extend(["-c:v".into(), codec.into()]);
            if use_vbr {
                args.extend(["-b:v".into(), bitrate_str]);
            } else {
                args.extend(["-crf".into(), opts.crf.to_string()]);
            }
            args.extend([
                "-preset".into(),
                opts.preset.clone(),
                "-pix_fmt".into(),
                opts.pix_fmt.clone(),
            ]);
            if let Some(tune) = &opts.tune {
                args.extend(["-tune".into(), tune.clone()]);
            }
        }
        "libvpx-vp9" => {
            args.extend(["-c:v".into(), "libvpx-vp9".into()]);
            if use_vbr {
                args.extend(["-b:v".into(), bitrate_str]);
            } else {
                args.extend(["-crf".into(), opts.crf.to_string(), "-b:v".into(), "0".into()]);
            }
            args.extend(["-row-mt".into(), "1".into(), "-pix_fmt".into(), opts.pix_fmt.clone()]);
        }
        "h264_nvenc" | "hevc_nvenc" => {
            args.extend(["-c:v".into(), codec.into(), "-rc".into(), "vbr".into()]);
            if use_vbr {
                args.extend(["-b:v".into(), bitrate_str]);
            } else {
                args.extend(["-cq".into(), opts.crf.to_string(), "-b:v".into(), "0".into()]);
            }
            args.extend([
                "-preset".into(),
                map_nvenc_preset(&opts.preset).into(),
                "-pix_fmt".into(),
                opts.pix_fmt.clone(),
            ]);
        }
        "h264_qsv" | "hevc_qsv" => {
            args.extend(["-c:v".into(), codec.into()]);
            if use_vbr {
                args.extend(["-b:v".into(), bitrate_str]);
            } else {
                args.extend(["-global_quality".into(), opts.crf.to_string()]);
            }
            args.extend([
                "-preset".into(),
                map_qsv_preset(&opts.preset).into(),
                "-pix_fmt".into(),
                opts.pix_fmt.clone(),
            ]);
        }
        "h264_amf" | "hevc_amf" => {
            args.extend(["-c:v".into(), codec.into()]);
            if use_vbr {
                args.extend(["-rc".into(), "vbr_peak".into(), "-b:v".into(), bitrate_str]);
            } else {
                let qp = opts.crf.to_string();
                args.extend([
                    "-rc".into(),
                    "cqp".into(),
                    "-qp_i".into(),
                    qp.clone(),
                    "-qp_p".into(),
                    qp,
                ]);
            }
            args.extend([
                "-quality".into(),
                map_amf_quality(&opts.preset).into(),
                "-pix_fmt".into(),
                opts.pix_fmt.clone(),
            ]);
        }
        "h264_videotoolbox" | "hevc_videotoolbox" => {
            args.extend(["-c:v".into(), codec.into()]);
            if use_vbr {
                args.extend(["-b:v".into(), bitrate_str]);
            } else {
                let qv = (((51_i32 - opts.crf as i32) * 100) / 51).clamp(20, 95);
                args.extend(["-q:v".into(), qv.to_string()]);
            }
            args.extend(["-pix_fmt".into(), opts.pix_fmt.clone()]);
        }
        _ => {
            args.extend([
                "-c:v".into(),
                "libx264".into(),
                "-crf".into(),
                opts.crf.to_string(),
                "-preset".into(),
                opts.preset.clone(),
                "-pix_fmt".into(),
                opts.pix_fmt.clone(),
            ]);
        }
    }

    if let Some(max_kbps) = opts.max_bitrate_kbps {
        args.extend([
            "-maxrate".into(),
            format!("{}k", max_kbps),
            "-bufsize".into(),
            format!("{}k", max_kbps.saturating_mul(2)),
        ]);
    }

    if opts.container == "mp4" && is_hevc_codec(codec) {
        args.extend(["-tag:v".into(), "hvc1".into()]);
    }

    if !has_audio || opts.audio_mode == "mute" {
        args.push("-an".to_string());
    } else {
        match opts.audio_mode.as_str() {
            "copy" => args.extend(["-c:a".into(), "copy".into()]),
            "aac_192" => args.extend(["-c:a".into(), "aac".into(), "-b:a".into(), "192k".into()]),
            "aac_320" => args.extend(["-c:a".into(), "aac".into(), "-b:a".into(), "320k".into()]),
            "opus_96" => args.extend(["-c:a".into(), "libopus".into(), "-b:a".into(), "96k".into()]),
            "flac" => args.extend(["-c:a".into(), "flac".into()]),
            _ => args.extend(["-c:a".into(), "aac".into(), "-b:a".into(), "128k".into()]),
        }
    }

    if opts.container == "mp4" {
        args.extend(["-movflags".into(), "+faststart".into()]);
    }

    args.extend(opts.extra_args.clone());
    args.push(output_path.to_owned());
    args
}

fn paths_match(a: &str, b: &str) -> bool {
    let pa = Path::new(a);
    let pb = Path::new(b);
    if let (Ok(ca), Ok(cb)) = (std::fs::canonicalize(pa), std::fs::canonicalize(pb)) {
        return ca == cb;
    }
    #[cfg(target_os = "windows")]
    return a.eq_ignore_ascii_case(b);
    #[cfg(not(target_os = "windows"))]
    return a == b;
}

fn publish_compressed_video(
    temporary: tempfile::TempPath,
    destination: &Path,
) -> Result<(), String> {
    temporary
        .persist_noclobber(destination)
        .map_err(|err| match err.error.kind() {
            std::io::ErrorKind::AlreadyExists => "err_compress_output_exists".to_owned(),
            _ => format!("err_save_compressed_video:{}", err.error),
        })
}

pub(super) async fn tool_compress_video(
    app: &AppHandle,
    run_id: &str,
    input_path: &str,
    params: &Value,
) -> Result<Value, String> {
    let opts = CompressOptions::from_params(params)?;
    let trimmed_input = input_path.trim();
    if paths_match(trimmed_input, &opts.output_path) {
        return Err("err_same_input_output_path".into());
    }

    let destination = std::path::absolute(&opts.output_path)
        .map_err(|e| format!("err_save_compressed_video:{e}"))?;
    let parent = destination
        .parent()
        .ok_or_else(|| "err_output_path_required".to_string())?;
    match tokio::fs::symlink_metadata(&destination).await {
        Ok(_) => return Err("err_compress_output_exists".into()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(format!("err_save_compressed_video:{e}")),
    }

    let probe = probe_media(app, trimmed_input).await?;
    let db = app.state::<db::DatabaseState>();
    let Some(state) = tool_tasks::update_running_progress(
        &db,
        "compress",
        run_id,
        Some("compressing"),
        Some(0.0),
    )?
    else {
        return Err("err_tool_cancelled".into());
    };
    let _ = app.emit("tool-task-state-changed", state);

    tokio::fs::create_dir_all(parent)
        .await
        .map_err(|e| format!("err_create_dir:{e}"))?;
    let suffix = destination
        .extension()
        .and_then(|extension| extension.to_str())
        .map(|extension| format!(".{extension}"))
        .unwrap_or_default();
    // Only the staging file belongs to this run; never clean up the destination.
    let temporary = tempfile::Builder::new()
        .prefix(".yt-dlp-compress-")
        .suffix(&suffix)
        .tempfile_in(parent)
        .map_err(|e| format!("err_save_compressed_video:{e}"))?
        .into_temp_path();

    let temporary_path = temporary
        .to_str()
        .ok_or_else(|| "err_output_path_required".to_string())?;
    let args = build_compress_args(trimmed_input, &opts, probe.has_audio, temporary_path);
    let started = Instant::now();
    run_ffmpeg_with_progress(app, "compress", run_id, args, probe.duration).await?;

    let output_size = tokio::fs::metadata(&temporary)
        .await
        .map_err(|e| format!("err_save_compressed_video:{e}"))?
        .len();
    if output_size == 0 {
        return Err("err_save_compressed_video".into());
    }
    if !tool_tasks::get_state(&db, "compress")?
        .is_some_and(|state| state.run_id == run_id && state.status == "running")
    {
        return Err("err_tool_cancelled".into());
    }
    publish_compressed_video(temporary, &destination)?;

    let result = VideoCompressResult {
        input_path: trimmed_input.to_owned(),
        output_path: opts.output_path,
        input_size: probe.file_size,
        output_size,
        duration: probe.duration,
        elapsed_ms: started.elapsed().as_millis() as u64,
    };

    serde_json::to_value(result).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn base_opts() -> CompressOptions {
        CompressOptions {
            output_path: "out.mp4".into(),
            container: "mp4".into(),
            video_codec: "libx264".into(),
            rate_control: "crf".into(),
            crf: 23,
            video_bitrate_kbps: 2500,
            max_bitrate_kbps: None,
            preset: "medium".into(),
            resolution: "original".into(),
            fps: None,
            pix_fmt: "yuv420p".into(),
            tune: None,
            audio_mode: "aac_128".into(),
            extra_args: vec![],
        }
    }

    #[test]
    fn test_publish_compressed_video_preserves_existing_destination() {
        let dir = tempfile::tempdir().unwrap();
        let destination = dir.path().join("out.mp4");
        let temporary = tempfile::NamedTempFile::new_in(dir.path())
            .unwrap()
            .into_temp_path();
        let temporary_path = temporary.to_path_buf();
        std::fs::write(&temporary, b"new export").unwrap();
        std::fs::write(&destination, b"existing export").unwrap();

        assert_eq!(
            publish_compressed_video(temporary, &destination),
            Err("err_compress_output_exists".into())
        );
        assert_eq!(std::fs::read(&destination).unwrap(), b"existing export");
        assert!(!temporary_path.exists());
        let fresh = tempfile::NamedTempFile::new_in(dir.path())
            .unwrap()
            .into_temp_path();
        let fresh_path = fresh.to_path_buf();
        std::fs::write(&fresh, b"new export").unwrap();
        let new_destination = dir.path().join("fresh.mp4");
        publish_compressed_video(fresh, &new_destination).unwrap();
        assert_eq!(std::fs::read(&new_destination).unwrap(), b"new export");
        assert!(!fresh_path.exists());
    }

    #[test]
    fn test_build_compress_args_mp4_720p() {
        let mut opts = base_opts();
        opts.resolution = "720p".into();
        let args = build_compress_args("in.mp4", &opts, true, &opts.output_path);
        assert!(args.contains(&"libx264".to_string()));
        assert!(args.contains(&"23".to_string()));
        assert!(args.contains(&"+faststart".to_string()));
        assert!(args.contains(&"aac".to_string()));
        assert!(args.iter().any(|a| a.contains("min(720,ih)")));
    }

    #[test]
    fn test_build_compress_args_nvenc_vbr_fps_10bit() {
        let mut opts = base_opts();
        opts.video_codec = "hevc_nvenc".into();
        opts.rate_control = "vbr".into();
        opts.video_bitrate_kbps = 4000;
        opts.max_bitrate_kbps = Some(6000);
        opts.fps = Some(30);
        opts.pix_fmt = "yuv420p10le".into();
        opts.preset = "slow".into();
        opts.audio_mode = "flac".into();

        let args = build_compress_args("in.mp4", &opts, true, &opts.output_path);
        assert!(args.contains(&"hevc_nvenc".to_string()));
        assert!(args.contains(&"4000k".to_string()));
        assert!(args.contains(&"6000k".to_string()));
        assert!(args.contains(&"12000k".to_string()));
        assert!(args.contains(&"p7".to_string()));
        assert!(args.contains(&"hvc1".to_string()));
        assert!(args.contains(&"flac".to_string()));
        assert!(args.iter().any(|a| a.contains("fps=30")));
    }

    #[test]
    fn test_build_compress_args_no_audio() {
        let mut opts = base_opts();
        opts.output_path = "out.mkv".into();
        opts.container = "mkv".into();
        opts.video_codec = "libx265".into();
        opts.crf = 26;
        opts.preset = "fast".into();

        let args = build_compress_args("in.mp4", &opts, false, &opts.output_path);
        assert!(args.contains(&"-an".to_string()));
        assert!(!args.contains(&"+faststart".to_string()));
    }
}
