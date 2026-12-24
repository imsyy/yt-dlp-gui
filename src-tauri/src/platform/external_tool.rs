//! 外部工具进程的启动环境。

use std::ffi::OsStr;

/// AppImage 的 AppRun 为 GUI 注入的库路径不能传给宿主工具及其子进程。
/// 仅调整子进程环境，不影响 GUI、自定义宿主库路径或其他平台。
pub(crate) fn command(program: impl AsRef<OsStr>) -> tokio::process::Command {
    #[cfg(target_os = "linux")]
    {
        let mut cmd = std::process::Command::new(program);
        if let Some(appdir) = std::env::var_os("APPDIR") {
            let appdir = std::path::Path::new(&appdir);
            if appdir.is_absolute() && appdir.parent().is_some() {
                clean_appimage_env(&mut cmd, appdir, |name| std::env::var_os(name));
            }
        }
        cmd.into()
    }

    #[cfg(not(target_os = "linux"))]
    tokio::process::Command::new(program)
}

#[cfg(target_os = "linux")]
fn clean_appimage_env(
    cmd: &mut std::process::Command,
    appdir: &std::path::Path,
    env: impl Fn(&str) -> Option<std::ffi::OsString>,
) {
    use std::path::Path;

    // PyInstaller 的 yt-dlp 会为 FFmpeg 恢复 LD_LIBRARY_PATH_ORIG。
    for name in ["LD_LIBRARY_PATH", "LD_LIBRARY_PATH_ORIG", "PYTHONPATH"] {
        let Some(value) = env(name) else {
            continue;
        };
        let paths: Vec<_> = std::env::split_paths(&value).collect();
        if !paths.iter().any(|path| path.starts_with(appdir)) {
            continue;
        }
        // AppRun 在原变量未设置时仍会添加末尾分隔符，不能把它变成当前目录搜索路径。
        let host_paths: Vec<_> = paths
            .iter()
            .filter(|path| !path.starts_with(appdir) && !path.as_os_str().is_empty())
            .collect();
        if host_paths.is_empty() {
            cmd.env_remove(name);
        } else if let Ok(value) = std::env::join_paths(host_paths) {
            cmd.env(name, value);
        }
    }

    // 原生 Python 版 yt-dlp 不能使用 AppDir 内的 Python 标准库前缀。
    if env("PYTHONHOME").is_some_and(|home| Path::new(&home).starts_with(appdir)) {
        cmd.env_remove("PYTHONHOME");
    }
}

#[cfg(all(test, target_os = "linux"))]
mod tests {
    use super::clean_appimage_env;
    use std::{collections::HashMap, ffi::OsString, path::Path, process::Command};

    #[test]
    fn removes_only_appimage_paths_from_tool_environment() {
        let env = HashMap::from([
            (
                "LD_LIBRARY_PATH",
                "/tmp/.mount_ydl/usr/lib/:/host/lib:/tmp/.mount_ydl-other/lib:",
            ),
            ("LD_LIBRARY_PATH_ORIG", "/tmp/.mount_ydl/lib/:"),
            (
                "PYTHONPATH",
                "/tmp/.mount_ydl/usr/share/pyshared/:/host/python",
            ),
            ("PYTHONHOME", "/tmp/.mount_ydl/usr/"),
            ("PATH", "/tmp/.mount_ydl/usr/bin:/usr/bin"),
        ]);
        let mut cmd = Command::new("ffmpeg");
        clean_appimage_env(&mut cmd, Path::new("/tmp/.mount_ydl"), |name| {
            env.get(name).map(OsString::from)
        });
        let changes: HashMap<_, _> = cmd.get_envs().collect();
        assert_eq!(
            changes[std::ffi::OsStr::new("LD_LIBRARY_PATH")],
            Some(std::ffi::OsStr::new("/host/lib:/tmp/.mount_ydl-other/lib"))
        );
        assert_eq!(changes[std::ffi::OsStr::new("LD_LIBRARY_PATH_ORIG")], None);
        assert_eq!(
            changes[std::ffi::OsStr::new("PYTHONPATH")],
            Some(std::ffi::OsStr::new("/host/python"))
        );
        assert_eq!(changes[std::ffi::OsStr::new("PYTHONHOME")], None);
        assert!(!changes.contains_key(std::ffi::OsStr::new("PATH")));
    }

    #[test]
    fn preserves_host_only_or_missing_variables() {
        let mut cmd = Command::new("yt-dlp");
        clean_appimage_env(&mut cmd, Path::new("/tmp/.mount_ydl"), |name| match name {
            "LD_LIBRARY_PATH" | "PYTHONPATH" | "PYTHONHOME" => Some("/host/lib".into()),
            _ => None,
        });
        assert_eq!(cmd.get_envs().count(), 0);
    }
}
