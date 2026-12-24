//! 工具箱共用的 FFmpeg / FFprobe 基础设施：可执行文件探测、媒体分析与带进度的进程执行。

#[cfg(target_os = "windows")]
use crate::commands::CREATE_NO_WINDOW;
use crate::db::{self, tool_tasks};
use crate::platform::process::ProcessRegistry;
use crate::utils;
use serde::Serialize;
use serde_json::Value;
use std::collections::VecDeque;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter, Manager};
use tokio::io::{AsyncBufReadExt, BufReader};

/// 媒体探测结果（供压缩、裁剪、转换等工具复用）
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MediaProbeInfo {
    pub path: String,
    pub file_size: u64,
    pub duration: Option<f64>,
    pub width: Option<u32>,
    pub height: Option<u32>,
    pub fps: Option<f64>,
    pub video_codec: Option<String>,
    pub audio_codec: Option<String>,
    pub has_audio: bool,
    pub bit_rate: Option<u64>,
}

fn executable_available(path: &Path) -> bool {
    path.exists() || (!path.is_absolute() && which::which(path).is_ok())
}

/// 获取可用的 ffmpeg 路径，未安装时返回 `err_ffmpeg_not_installed`
pub(super) fn require_ffmpeg_path(app: &AppHandle) -> Result<PathBuf, String> {
    let path = utils::get_ffmpeg_path(app)?;
    if !executable_available(&path) {
        return Err("err_ffmpeg_not_installed".into());
    }
    Ok(path)
}

/// 获取可用的 ffprobe 路径，未安装时返回 `err_ffmpeg_not_installed`
pub(super) fn require_ffprobe_path(app: &AppHandle) -> Result<PathBuf, String> {
    let path = utils::get_ffprobe_path(app)?;
    if !executable_available(&path) {
        return Err("err_ffmpeg_not_installed".into());
    }
    Ok(path)
}

fn parse_fps(raw: &str) -> Option<f64> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed == "0/0" {
        return None;
    }
    if let Some((num, den)) = trimmed.split_once('/') {
        let n = num.parse::<f64>().ok()?;
        let d = den.parse::<f64>().ok()?;
        if d > 0.0 {
            Some((n / d * 100.0).round() / 100.0)
        } else {
            None
        }
    } else {
        trimmed.parse::<f64>().ok()
    }
}

/// 使用 ffprobe 探测本地媒体文件信息
pub(super) async fn probe_media(app: &AppHandle, input_path: &str) -> Result<MediaProbeInfo, String> {
    let path = Path::new(input_path);
    if !path.is_file() {
        return Err("err_input_file_not_found".into());
    }
    let file_size = tokio::fs::metadata(path)
        .await
        .map(|meta| meta.len())
        .unwrap_or(0);

    let ffprobe_path = require_ffprobe_path(app)?;
    let mut cmd = crate::platform::external_tool::command(&ffprobe_path);
    cmd.args([
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        input_path,
    ])
    .stdin(Stdio::null())
    .stdout(Stdio::piped())
    .stderr(Stdio::piped())
    .kill_on_drop(true);
    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let output = cmd
        .output()
        .await
        .map_err(|e| format!("err_run_ffprobe:{}", e))?;
    if !output.status.success() {
        return Err("err_ffprobe_failed".into());
    }

    let json: Value = serde_json::from_slice(&output.stdout)
        .map_err(|e| format!("err_parse_ffprobe:{}", e))?;

    let format = json.get("format");
    let duration = format
        .and_then(|f| f.get("duration"))
        .and_then(Value::as_str)
        .and_then(|s| s.parse::<f64>().ok())
        .filter(|d| d.is_finite() && *d > 0.0);
    let bit_rate = format
        .and_then(|f| f.get("bit_rate"))
        .and_then(Value::as_str)
        .and_then(|s| s.parse::<u64>().ok());

    let streams = json
        .get("streams")
        .and_then(Value::as_array)
        .map(Vec::as_slice)
        .unwrap_or(&[]);

    let video_stream = streams
        .iter()
        .find(|s| s.get("codec_type").and_then(Value::as_str) == Some("video"));
    let audio_stream = streams
        .iter()
        .find(|s| s.get("codec_type").and_then(Value::as_str) == Some("audio"));

    let width = video_stream
        .and_then(|s| s.get("width"))
        .and_then(Value::as_u64)
        .map(|v| v as u32);
    let height = video_stream
        .and_then(|s| s.get("height"))
        .and_then(Value::as_u64)
        .map(|v| v as u32);
    let fps = video_stream
        .and_then(|s| {
            s.get("avg_frame_rate")
                .or_else(|| s.get("r_frame_rate"))
                .and_then(Value::as_str)
        })
        .and_then(parse_fps);
    let video_codec = video_stream
        .and_then(|s| s.get("codec_name"))
        .and_then(Value::as_str)
        .map(str::to_owned);
    let audio_codec = audio_stream
        .and_then(|s| s.get("codec_name"))
        .and_then(Value::as_str)
        .map(str::to_owned);

    Ok(MediaProbeInfo {
        path: input_path.to_owned(),
        file_size,
        duration,
        width,
        height,
        fps,
        video_codec,
        audio_codec,
        has_audio: audio_stream.is_some(),
        bit_rate,
    })
}

/// 前端即时探测本地媒体文件元数据
#[tauri::command]
pub async fn tool_probe_media(app: AppHandle, path: String) -> Result<MediaProbeInfo, String> {
    probe_media(&app, path.trim()).await
}

/// 当前设备真实可用的硬件加速信息
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct HwAccelOption {
    pub id: String,
    pub label: String,
}

/// 当前 FFmpeg 在本机真实可用的视频编码加速清单
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AvailableVideoEncoders {
    pub hw_accels: Vec<HwAccelOption>,
    pub encoders: Vec<String>,
}

static ENCODERS_CACHE: std::sync::OnceLock<
    tokio::sync::Mutex<Option<(PathBuf, AvailableVideoEncoders)>>,
> = std::sync::OnceLock::new();

fn parse_encoder_names(stdout: &str) -> Vec<String> {
    let tracked = [
        "libx264",
        "libx265",
        "libvpx-vp9",
        "h264_nvenc",
        "hevc_nvenc",
        "h264_qsv",
        "hevc_qsv",
        "h264_amf",
        "hevc_amf",
        "h264_videotoolbox",
        "hevc_videotoolbox",
    ];
    let mut found = Vec::new();
    for line in stdout.lines() {
        let trimmed = line.trim_start();
        // ffmpeg -encoders 输出格式如 " V..... libx264 ..."
        if !trimmed.starts_with('V') {
            continue;
        }
        if let Some(name) = trimmed.split_whitespace().nth(1) {
            if tracked.contains(&name) && !found.iter().any(|item| item == name) {
                found.push(name.to_string());
            }
        }
    }
    found
}

fn platform_hw_candidates() -> &'static [(&'static str, &'static str, &'static str)] {
    #[cfg(target_os = "windows")]
    {
        &[
            ("nvenc", "NVIDIA NVENC", "h264_nvenc"),
            ("amf", "AMD AMF", "h264_amf"),
            ("qsv", "Intel QSV", "h264_qsv"),
        ]
    }
    #[cfg(target_os = "macos")]
    {
        &[("videotoolbox", "Apple VideoToolbox", "h264_videotoolbox")]
    }
    #[cfg(not(any(target_os = "windows", target_os = "macos")))]
    {
        &[
            ("nvenc", "NVIDIA NVENC", "h264_nvenc"),
            ("qsv", "Intel QSV", "h264_qsv"),
        ]
    }
}

/// 对单个硬件编码器执行极轻量的 1 帧探活，确认当前设备驱动与硬件真实可用
async fn probe_single_hw_encoder(ffmpeg_path: &Path, encoder: &str) -> bool {
    let mut cmd = crate::platform::external_tool::command(ffmpeg_path);
    cmd.args([
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=256x256:d=0.04",
        "-frames:v",
        "1",
        "-c:v",
        encoder,
        "-f",
        "null",
        "-",
    ])
    .stdin(Stdio::null())
    .stdout(Stdio::null())
    .stderr(Stdio::null())
    .kill_on_drop(true);
    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);

    matches!(
        tokio::time::timeout(Duration::from_secs(3), cmd.status()).await,
        Ok(Ok(status)) if status.success()
    )
}

/// 探测当前设备与 FFmpeg 真实可用的视频硬件加速（按当前平台过滤并带内存缓存）
#[tauri::command]
pub async fn tool_get_video_encoders(app: AppHandle) -> Result<AvailableVideoEncoders, String> {
    let ffmpeg_path = require_ffmpeg_path(&app)?;
    let cache = ENCODERS_CACHE.get_or_init(|| tokio::sync::Mutex::new(None));
    {
        let guard = cache.lock().await;
        if let Some((cached_path, cached_res)) = guard.as_ref() {
            if cached_path == &ffmpeg_path {
                return Ok(cached_res.clone());
            }
        }
    }

    let mut cmd = crate::platform::external_tool::command(&ffmpeg_path);
    cmd.args(["-hide_banner", "-encoders"])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .kill_on_drop(true);
    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let output = cmd
        .output()
        .await
        .map_err(|e| format!("err_run_ffmpeg:{}", e))?;
    if !output.status.success() {
        return Err("err_ffmpeg_failed".into());
    }

    let encoders = parse_encoder_names(&String::from_utf8_lossy(&output.stdout));
    let candidates: Vec<_> = platform_hw_candidates()
        .iter()
        .filter(|(_, _, probe_enc)| encoders.iter().any(|e| e == probe_enc))
        .copied()
        .collect();

    let mut hw_accels = Vec::new();
    let probe_futures = candidates
        .iter()
        .map(|(_, _, probe_enc)| probe_single_hw_encoder(&ffmpeg_path, probe_enc));
    let results = futures_util::future::join_all(probe_futures).await;

    for ((id, label, _), available) in candidates.into_iter().zip(results.into_iter()) {
        if available {
            hw_accels.push(HwAccelOption {
                id: id.to_string(),
                label: label.to_string(),
            });
        }
    }

    let result = AvailableVideoEncoders {
        hw_accels,
        encoders,
    };
    let mut guard = cache.lock().await;
    *guard = Some((ffmpeg_path, result.clone()));
    Ok(result)
}

/// 解析 `HH:MM:SS.ffffff` 或纯秒数为秒数
pub(super) fn parse_ffmpeg_time_secs(raw: &str) -> Option<f64> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed == "N/A" {
        return None;
    }
    let parts: Vec<&str> = trimmed.split(':').collect();
    if parts.len() == 3 {
        let h = parts[0].parse::<f64>().ok()?;
        let m = parts[1].parse::<f64>().ok()?;
        let s = parts[2].parse::<f64>().ok()?;
        return Some(h * 3600.0 + m * 60.0 + s);
    }
    trimmed.parse::<f64>().ok()
}

/// 解析 ffmpeg `-progress pipe:1` 单行，返回当前已处理秒数或结束信号
enum ProgressLine {
    TimeSecs(f64),
    End,
    Other,
}

fn parse_progress_line(line: &str) -> ProgressLine {
    let Some((key, value)) = line.trim().split_once('=') else {
        return ProgressLine::Other;
    };
    match key.trim() {
        "out_time_us" => {
            if let Ok(us) = value.trim().parse::<i64>() {
                if us >= 0 {
                    return ProgressLine::TimeSecs(us as f64 / 1_000_000.0);
                }
            }
            ProgressLine::Other
        }
        "out_time" => match parse_ffmpeg_time_secs(value) {
            Some(secs) if secs >= 0.0 => ProgressLine::TimeSecs(secs),
            _ => ProgressLine::Other,
        },
        "progress" if value.trim() == "end" => ProgressLine::End,
        _ => ProgressLine::Other,
    }
}

/// 向工具任务表与前端事件广播节流后的进度更新
fn emit_task_progress(app: &AppHandle, tool_id: &str, run_id: &str, progress: f64) {
    let rounded = (progress * 10.0).round() / 10.0;
    let db = app.state::<db::DatabaseState>();
    if let Ok(Some(state)) =
        tool_tasks::update_running_progress(&db, tool_id, run_id, None, Some(rounded))
    {
        let _ = app.emit("tool-task-state-changed", state);
    }
}

/// 运行 FFmpeg 并实时将 `-progress pipe:1` 同步到工具任务进度。
///
/// - 自动注入 `-progress pipe:1 -nostats`，调用方无需重复传入；
/// - 登记 pid 到 `ProcessRegistry`，支持 `tool_cancel_task` 终止进程树；
/// - 并发读取 stdout 与 stderr，防止管道缓冲区阻塞。
pub(super) async fn run_ffmpeg_with_progress(
    app: &AppHandle,
    tool_id: &str,
    run_id: &str,
    args: Vec<String>,
    total_duration: Option<f64>,
) -> Result<(), String> {
    let ffmpeg_path = require_ffmpeg_path(app)?;

    let mut full_args = vec!["-progress".to_string(), "pipe:1".to_string(), "-nostats".to_string()];
    full_args.extend(args);

    let mut cmd = crate::platform::external_tool::command(&ffmpeg_path);
    cmd.args(&full_args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .kill_on_drop(true);
    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let mut child = cmd.spawn().map_err(|e| format!("err_run_ffmpeg:{}", e))?;
    if let Some(pid) = child.id() {
        app.state::<ProcessRegistry>().register(run_id, pid);
    }

    let stdout = child.stdout.take();
    let stderr = child.stderr.take();

    let stderr_handle = tokio::spawn(async move {
        let mut tail: VecDeque<String> = VecDeque::with_capacity(30);
        if let Some(err) = stderr {
            let mut lines = BufReader::new(err).lines();
            while let Ok(Some(line)) = lines.next_line().await {
                if tail.len() >= 30 {
                    tail.pop_front();
                }
                tail.push_back(line);
            }
        }
        tail
    });

    if let Some(out) = stdout {
        let mut lines = BufReader::new(out).lines();
        let mut last_emit = Instant::now();
        let mut last_percent = -1.0_f64;

        while let Ok(Some(line)) = lines.next_line().await {
            match parse_progress_line(&line) {
                ProgressLine::TimeSecs(secs) => {
                    if let Some(total) = total_duration.filter(|d| *d > 0.0) {
                        let percent = (secs / total * 100.0).clamp(0.0, 99.9);
                        if (percent - last_percent).abs() >= 0.5
                            || last_emit.elapsed() >= Duration::from_millis(250)
                        {
                            last_percent = percent;
                            last_emit = Instant::now();
                            emit_task_progress(app, tool_id, run_id, percent);
                        }
                    }
                }
                ProgressLine::End => {
                    emit_task_progress(app, tool_id, run_id, 100.0);
                }
                ProgressLine::Other => {}
            }
        }
    }

    let status = child.wait().await;
    app.state::<ProcessRegistry>().take(run_id);
    let stderr_tail = stderr_handle.await.unwrap_or_default();

    let status = status.map_err(|e| format!("err_run_ffmpeg:{}", e))?;
    if status.success() {
        Ok(())
    } else {
        let detail = stderr_tail
            .iter()
            .rev()
            .find(|line| !line.trim().is_empty())
            .cloned()
            .unwrap_or_else(|| format!("exit code {:?}", status.code()));
        Err(format!("err_ffmpeg_failed:{}", detail))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_ffmpeg_time_secs() {
        assert_eq!(parse_ffmpeg_time_secs("00:01:30.500000"), Some(90.5));
        assert_eq!(parse_ffmpeg_time_secs("01:00:00.00"), Some(3600.0));
        assert_eq!(parse_ffmpeg_time_secs("N/A"), None);
    }

    #[test]
    fn test_parse_progress_line() {
        match parse_progress_line("out_time_us=15500000") {
            ProgressLine::TimeSecs(s) => assert!((s - 15.5).abs() < 1e-6),
            _ => panic!("expected TimeSecs"),
        }
        assert!(matches!(parse_progress_line("progress=end"), ProgressLine::End));
        assert!(matches!(parse_progress_line("frame=120"), ProgressLine::Other));
    }

    #[test]
    fn test_parse_fps() {
        assert_eq!(parse_fps("30000/1001"), Some(29.97));
        assert_eq!(parse_fps("60/1"), Some(60.0));
        assert_eq!(parse_fps("0/0"), None);
    }
}
