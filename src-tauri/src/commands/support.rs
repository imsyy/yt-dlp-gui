//! 命令处理器共享的 yt-dlp、HTTP 与路径辅助函数

use crate::platform::process::ProcessRegistry;
use crate::utils;
use serde_json::Value;
use std::process::Stdio;
use std::time::Duration;
use tauri::{AppHandle, Manager};

#[cfg(target_os = "windows")]
use super::CREATE_NO_WINDOW;

/// 默认 HTTP 请求超时时间（5 分钟）
const HTTP_TIMEOUT: Duration = Duration::from_secs(300);

/// 向参数列表追加 Cookie 和代理相关参数
pub fn append_cookie_proxy_args(
    args: &mut Vec<String>,
    cookie_file: Option<&str>,
    cookie_browser: Option<&str>,
    proxy: Option<&str>,
) {
    if let Some(cf) = cookie_file {
        if !cf.is_empty() {
            args.push("--cookies".to_string());
            args.push(cf.to_string());
        }
    }
    if let Some(browser) = cookie_browser {
        if !browser.is_empty() {
            args.push("--cookies-from-browser".to_string());
            args.push(browser.to_string());
        }
    }
    if let Some(p) = proxy {
        if !p.is_empty() {
            args.push("--proxy".to_string());
            args.push(p.to_string());
        }
    }
}

/// 构建带可选代理和超时的 HTTP 客户端
pub fn build_http_client(proxy: Option<&str>) -> Result<reqwest::Client, String> {
    let mut builder = reqwest::Client::builder().timeout(HTTP_TIMEOUT);
    if let Some(p) = proxy {
        if !p.is_empty() {
            let reqwest_proxy =
                reqwest::Proxy::all(p).map_err(|e| format!("err_proxy_config:{}", e))?;
            builder = builder.proxy(reqwest_proxy);
        }
    }
    builder
        .build()
        .map_err(|e| format!("err_create_http_client:{}", e))
}

/// 启动 yt-dlp 子进程并等待结束，返回完整输出。
///
/// 统一处理各调用点都需要的那套样板：UTF-8 环境变量、置空 stdin（tokio 的 spawn
/// 默认继承 stdin，会让 yt-dlp 等待输入挂住）、隐藏 Windows 控制台窗口、
/// `kill_on_drop` 兜底回收，以及 `run_id` 非空时的 pid 登记/注销。
///
/// pid 的注销放在等待结果之外无条件执行：若写在 `?` 之后，等待报错时 pid 会永久
/// 残留在注册表里，同一个 `run_id` 再也无法被取消。把这段逻辑收进单一函数，
/// 调用方就无法再写漏。
pub async fn run_ytdlp_capture(
    app: &AppHandle,
    run_id: Option<&str>,
    args: Vec<String>,
) -> Result<std::process::Output, String> {
    let ytdlp_path = utils::get_ytdlp_path(app)?;
    if !ytdlp_path.exists() {
        return Err("err_ytdlp_not_installed".to_string());
    }

    let mut cmd = crate::platform::external_tool::command(&ytdlp_path);
    cmd.args(&args)
        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .kill_on_drop(true);
    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let child = cmd.spawn().map_err(|e| format!("err_run_ytdlp:{}", e))?;
    if let Some(run_id) = run_id {
        if let Some(pid) = child.id() {
            app.state::<ProcessRegistry>().register(run_id, pid);
        }
    }

    let output = child.wait_with_output().await;
    if let Some(run_id) = run_id {
        app.state::<ProcessRegistry>().take(run_id);
    }
    output.map_err(|e| format!("err_run_ytdlp:{}", e))
}

#[derive(serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub struct VideoAnalysis {
    info: Value,
    playlist_incomplete: bool,
}

/// Home analysis keeps usable playlist entries, but must not hide an extractor failure.
pub async fn analyze_video_json(
    app: &AppHandle,
    url: &str,
    extra_args: &[&str],
    cookie_file: Option<&str>,
    cookie_browser: Option<&str>,
    proxy: Option<&str>,
) -> Result<VideoAnalysis, String> {
    let output = capture_ytdlp_json(
        app,
        None,
        url,
        extra_args,
        cookie_file,
        cookie_browser,
        proxy,
    )
    .await?;
    analyze_video_output(&output)
}

fn analyze_video_output(output: &std::process::Output) -> Result<VideoAnalysis, String> {
    parse_video_analysis(
        &String::from_utf8_lossy(&output.stdout),
        &String::from_utf8_lossy(&output.stderr),
        output.status.success(),
    )
}

fn parse_video_analysis(
    stdout: &str,
    stderr: &str,
    succeeded: bool,
) -> Result<VideoAnalysis, String> {
    if let Some(info) = parse_json_from_stdout(stdout) {
        let is_playlist = matches!(
            info.get("_type").and_then(Value::as_str),
            Some("playlist" | "multi_video")
        );
        if is_playlist {
            let has_entries = info
                .get("entries")
                .and_then(Value::as_array)
                .is_some_and(|entries| entries.iter().any(Value::is_object));
            if has_entries {
                return Ok(VideoAnalysis {
                    info,
                    playlist_incomplete: !succeeded
                        || stderr
                            .lines()
                            .any(|line| line.trim_start().starts_with("ERROR:")),
                });
            }
            if succeeded && stderr.trim().is_empty() {
                return Err("err_parse_video_info:no_playlist_entries".to_string());
            }
        } else if succeeded {
            return Ok(VideoAnalysis {
                info,
                playlist_incomplete: false,
            });
        }
    }
    Err(json_capture_error(stdout, stderr))
}

/// Parse toolbox yt-dlp metadata and optionally register the process for cancellation.
pub async fn run_ytdlp_json_tracked(
    app: &AppHandle,
    run_id: Option<&str>,
    url: &str,
    extra_args: &[&str],
    cookie_file: Option<&str>,
    cookie_browser: Option<&str>,
    proxy: Option<&str>,
) -> Result<Value, String> {
    let output = capture_ytdlp_json(
        app,
        run_id,
        url,
        extra_args,
        cookie_file,
        cookie_browser,
        proxy,
    )
    .await?;
    let stdout = String::from_utf8_lossy(&output.stdout);
    parse_json_from_stdout(&stdout)
        .ok_or_else(|| json_capture_error(&stdout, &String::from_utf8_lossy(&output.stderr)))
}

async fn capture_ytdlp_json(
    app: &AppHandle,
    run_id: Option<&str>,
    url: &str,
    extra_args: &[&str],
    cookie_file: Option<&str>,
    cookie_browser: Option<&str>,
    proxy: Option<&str>,
) -> Result<std::process::Output, String> {
    let mut args = vec![
        "-J".to_string(),
        "--ignore-config".to_string(),
        "--color".to_string(),
        "never".to_string(),
        "--no-warnings".to_string(),
        // 网络异常时快速失败：默认 retries=10、无 socket 超时，会卡住几分钟
        "--socket-timeout".to_string(),
        "15".to_string(),
        "--retries".to_string(),
        "3".to_string(),
        "--extractor-retries".to_string(),
        "2".to_string(),
    ];
    args.extend(utils::build_js_runtime_args(app));
    args.extend(utils::build_ffmpeg_location_args(app));
    args.extend(utils::build_plugin_args(app));
    args.extend(utils::build_youtube_extractor_args());
    for a in extra_args {
        args.push(a.to_string());
    }
    append_cookie_proxy_args(&mut args, cookie_file, cookie_browser, proxy);
    args.push(url.to_string());

    run_ytdlp_capture(app, run_id, args).await
}

fn json_capture_error(stdout: &str, stderr: &str) -> String {
    let err = extract_ytdlp_error(stderr);
    if err.is_empty() {
        let stdout_err = stdout
            .lines()
            .filter(|line| line.trim_start().starts_with("ERROR:"))
            .collect::<Vec<_>>()
            .join("\n");
        if stdout_err.is_empty() {
            "err_parse_video_info:empty_json".to_string()
        } else {
            stdout_err
        }
    } else {
        err
    }
}

/// 从 yt-dlp stdout 输出中健壮地解析 JSON（支持单行、多行格式化及夹带日志输出）
pub fn parse_json_from_stdout(stdout: &str) -> Option<Value> {
    let trimmed = stdout.trim();
    if let Ok(value) = serde_json::from_str(trimmed) {
        return Some(value);
    }

    let mut remaining = trimmed;
    let mut fallback = None;
    while let Some(start) = remaining.find('{') {
        let candidate = &remaining[start..];
        let mut stream = serde_json::Deserializer::from_str(candidate).into_iter::<Value>();
        let result = stream.next();
        if matches!(&result, Some(Err(error)) if error.is_eof()) {
            // A truncated JSON document can contain complete nested objects.
            // Do not return one of those as if it were the missing outer value.
            return None;
        }
        if let Some(Ok(value)) = result {
            // All current callers expect -J metadata. Ignore valid JSON log
            // objects such as {} when a video or playlist follows them.
            let is_metadata = value.get("formats").is_some_and(Value::is_array)
                || value.get("entries").is_some_and(Value::is_array)
                || (value.get("id").is_some_and(Value::is_string)
                    && value.get("title").is_some_and(Value::is_string));
            if is_metadata {
                return Some(value);
            }
            if fallback.is_none() {
                fallback = Some(value);
            }
            // Let serde handle nesting, escaped quotes and braces in strings;
            // never treat part of a valid object as a separate candidate.
            remaining = &candidate[stream.byte_offset()..];
        } else {
            // A log message can contain an unmatched or non-JSON opening brace.
            // Resume after it so a later complete metadata object is still read.
            remaining = &candidate[1..];
        }
    }
    fallback
}

/// 从 yt-dlp stderr 输出中提取错误信息
pub fn extract_ytdlp_error(stderr: &str) -> String {
    let error_lines: Vec<&str> = stderr.lines().filter(|l| l.contains("ERROR:")).collect();
    if error_lines.is_empty() {
        stderr.trim().to_string()
    } else {
        error_lines.join("\n")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const PLAYLIST: &str = r#"{"_type":"playlist","entries":[{"id":"one","playlist_index":1},null,{"id":"three","playlist_index":3}]}"#;

    #[test]
    fn incomplete_playlist_keeps_metadata_and_indices() {
        for (stderr, succeeded) in [
            ("ERROR: [youtube] Item unavailable", false),
            ("ERROR: [youtube] Item unavailable", true),
            ("", false),
        ] {
            let analysis = parse_video_analysis(PLAYLIST, stderr, succeeded).unwrap();
            assert!(analysis.playlist_incomplete);
            assert_eq!(analysis.info["entries"][2]["playlist_index"], 3);
        }
    }

    #[cfg(unix)]
    #[test]
    fn partial_playlist_from_a_failed_child_process_remains_usable() {
        let output = std::process::Command::new("sh")
            .args([
                "-c",
                r#"printf '%s\n' "$1"; printf '%s\n' 'ERROR: item unavailable' >&2; exit 1"#,
                "fake-ytdlp",
                PLAYLIST,
            ])
            .output()
            .unwrap();
        assert!(!output.status.success());
        let playlist = analyze_video_output(&output).unwrap();
        assert!(playlist.playlist_incomplete);
        assert_eq!(playlist.info["entries"][2]["id"], "three");
    }

    #[test]
    fn successful_playlist_with_placeholders_is_not_necessarily_partial() {
        let analysis = parse_video_analysis(PLAYLIST, "WARNING: sample", true).unwrap();
        assert!(!analysis.playlist_incomplete);
    }

    #[test]
    fn no_usable_playlist_entries_or_failed_single_video_are_not_successes() {
        let empty = r#"{"_type":"playlist","entries":[null]}"#;
        assert_eq!(
            parse_video_analysis(empty, "", true).err().unwrap(),
            "err_parse_video_info:no_playlist_entries",
        );
        let single = r#"{"id":"video","title":"Video"}"#;
        assert!(parse_video_analysis(single, "ERROR: timeout", false).is_err());
        assert!(parse_video_analysis(single, "", true).is_ok());
    }

    #[test]
    fn test_parse_json_single_line() {
        let stdout = r#"{"id": "abc123", "title": "Test Video"}"#;
        let parsed = parse_json_from_stdout(stdout).unwrap();
        assert_eq!(parsed["id"], "abc123");
        assert_eq!(parsed["title"], "Test Video");
    }

    #[test]
    fn test_parse_json_multiline() {
        let stdout = r#"{
  "id": "multi123",
  "title": "Multiline Video",
  "formats": [
    {"format_id": "137", "height": 1080}
  ]
}"#;
        let parsed = parse_json_from_stdout(stdout).unwrap();
        assert_eq!(parsed["id"], "multi123");
        assert_eq!(parsed["formats"][0]["height"], 1080);
    }

    #[test]
    fn test_parse_json_with_surrounding_warnings() {
        let stdout = r#"[youtube] Extracting URL: https://example.com/watch?v=123
WARNING: [youtube] Some warning occurred
{
  "id": "123",
  "title": "Warning Handled"
}
[download] Some trailing info
"#;
        let parsed = parse_json_from_stdout(stdout).unwrap();
        assert_eq!(parsed["id"], "123");
        assert_eq!(parsed["title"], "Warning Handled");
    }

    #[test]
    fn test_parse_json_invalid() {
        let stdout = "ERROR: Video unavailable";
        assert!(parse_json_from_stdout(stdout).is_none());
    }

    #[test]
    fn skips_malformed_braces_in_surrounding_logs() {
        let stdout = "WARNING: 使用 {proxy}\nWARNING: unmatched {\n\
            {\"id\":\"video\",\"title\":\"Actual video\"}\nfinished {cleanup}";
        let parsed = parse_json_from_stdout(stdout).unwrap();
        assert_eq!(parsed["id"], "video");
    }

    #[test]
    fn prefers_metadata_after_valid_json_log_objects() {
        let stdout = r#"DEBUG: {}
DEBUG: {"message":"a quoted {\"id\":\"fake\",\"title\":\"log\"}"}
{"id":"video","title":"Actual video","formats":[{"format_id":"137"}]}
DEBUG: {"done":true}
"#;
        let parsed = parse_json_from_stdout(stdout).unwrap();
        assert_eq!(parsed["id"], "video");
        assert_eq!(parsed["formats"][0]["format_id"], "137");
    }

    #[test]
    fn preserves_multiline_video_and_braces_inside_strings() {
        let stdout = r#"DEBUG: {}
{
  "id": "video",
  "title": "Braces } and { with a \"quote\"",
  "formats": [{"format_id":"137","http_headers":{"User-Agent":"test {agent}"}}]
}
WARNING: trailing {noise}
"#;
        let parsed = parse_json_from_stdout(stdout).unwrap();
        assert_eq!(parsed["title"], "Braces } and { with a \"quote\"");
        assert_eq!(
            parsed["formats"][0]["http_headers"]["User-Agent"],
            "test {agent}"
        );
    }

    #[test]
    fn keeps_multiline_playlist_and_nested_entry_formats_together() {
        let stdout = r#"DEBUG: {not JSON}
{
  "_type": "playlist",
  "id": "playlist",
  "title": "Playlist",
  "entries": [
    {"id":"first","title":"First","formats":[{"format_id":"137"}]},
    {"id":"second","title":"Second","formats":[{"format_id":"140"}]}
  ]
}
DEBUG: {}
"#;
        let parsed = parse_json_from_stdout(stdout).unwrap();
        assert_eq!(parsed["id"], "playlist");
        assert_eq!(parsed["entries"].as_array().unwrap().len(), 2);
        assert_eq!(parsed["entries"][1]["formats"][0]["format_id"], "140");
    }

    #[test]
    fn retains_generic_json_compatibility_without_metadata() {
        assert_eq!(parse_json_from_stdout("{}"), Some(serde_json::json!({})));
        assert_eq!(
            parse_json_from_stdout(r#"[1, {"message":"ok"}]"#),
            Some(serde_json::json!([1, {"message":"ok"}]))
        );
        assert_eq!(
            parse_json_from_stdout(r#"DEBUG: {"message":"ok"} trailing {noise}"#),
            Some(serde_json::json!({"message":"ok"}))
        );
    }

    #[test]
    fn does_not_extract_nested_objects_from_truncated_metadata() {
        assert!(parse_json_from_stdout(
            r#"DEBUG: {}
{"id":"video","title":"Video","formats":[{"format_id":"137"}]"#
        )
        .is_none());
        assert!(parse_json_from_stdout(
            r#"{"id":"video","title":"Video","formats":[{"format_id":"137"}]"#
        )
        .is_none());
        assert!(parse_json_from_stdout(
            r#"{"_type":"playlist","entries":[{"id":"video","title":"Video"}]"#
        )
        .is_none());
    }
}
