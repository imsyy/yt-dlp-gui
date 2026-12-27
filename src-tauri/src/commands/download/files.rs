//! 下载结果文件操作命令。

use crate::db::DatabaseState;
use rusqlite::{params, Connection, OptionalExtension};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager};

const SHARED_OUTPUT: &str = "err_shared_output_file";
const UNVERIFIED_OUTPUT: &str = "err_output_file_check";
const CHECK_TIMEOUT: Duration = Duration::from_secs(5);

/// 批量检查文件是否存在
#[tauri::command]
pub fn check_files_exist(paths: Vec<String>) -> Vec<bool> {
    paths.iter().map(|p| Path::new(p).exists()).collect()
}

#[derive(Debug, PartialEq, Eq)]
struct OutputSnapshot {
    path: String,
    other_paths: Vec<String>,
}

/// 只读取已完成任务的输出路径，不读取可能很大的日志或参数。
fn output_snapshot(conn: &Connection, id: &str) -> Result<OutputSnapshot, String> {
    let path: String = conn
        .query_row(
            "SELECT output_file FROM tasks WHERE id = ?1 AND status = 'completed' \
             AND output_file IS NOT NULL AND output_file != ''",
            [id],
            |row| row.get(0),
        )
        .optional()
        .map_err(|_| UNVERIFIED_OUTPUT.to_string())?
        .ok_or("err_task_not_found")?;

    // 同一路径的常见情形直接拒绝，无须访问磁盘或遍历其他文件。
    let shared: bool = conn
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM tasks WHERE id != ?1 \
             AND status = 'completed' AND output_file = ?2)",
            params![id, path],
            |row| row.get(0),
        )
        .map_err(|_| UNVERIFIED_OUTPUT.to_string())?;
    if shared {
        return Err(SHARED_OUTPUT.into());
    }

    let mut stmt = conn
        .prepare(
            "SELECT DISTINCT output_file FROM tasks WHERE id != ?1 AND status = 'completed' \
             AND output_file IS NOT NULL AND output_file != '' ORDER BY output_file",
        )
        .map_err(|_| UNVERIFIED_OUTPUT.to_string())?;
    let other_paths = stmt
        .query_map([id], |row| row.get(0))
        .map_err(|_| UNVERIFIED_OUTPUT.to_string())?
        .collect::<Result<_, _>>()
        .map_err(|_| UNVERIFIED_OUTPUT.to_string())?;
    Ok(OutputSnapshot { path, other_paths })
}

fn read_output_snapshot(app: &AppHandle, id: &str) -> Result<OutputSnapshot, String> {
    let state = app.state::<DatabaseState>();
    let conn = state
        .conn
        .lock()
        .map_err(|_| UNVERIFIED_OUTPUT.to_string())?;
    output_snapshot(&conn, id)
}

/// 用实际文件系统解析路径别名；不存在的路径无须保护，无法核实的路径保守拒绝。
fn canonical_output(path: &str) -> Result<Option<PathBuf>, String> {
    match std::fs::canonicalize(path) {
        Ok(path) => Ok(Some(path)),
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(_) => Err(UNVERIFIED_OUTPUT.into()),
    }
}

struct CheckedOutput {
    snapshot: OutputSnapshot,
    canonical_path: PathBuf,
}

fn check_output_aliases(
    snapshot: OutputSnapshot,
    deadline: Instant,
) -> Result<Option<CheckedOutput>, String> {
    if Instant::now() >= deadline {
        return Err(UNVERIFIED_OUTPUT.into());
    }
    let Some(canonical_path) = canonical_output(&snapshot.path)? else {
        return Ok(None);
    };
    for path in &snapshot.other_paths {
        if Instant::now() >= deadline {
            return Err(UNVERIFIED_OUTPUT.into());
        }
        if canonical_output(path)?.as_ref() == Some(&canonical_path) {
            return Err(SHARED_OUTPUT.into());
        }
    }
    if Instant::now() >= deadline {
        return Err(UNVERIFIED_OUTPUT.into());
    }
    Ok(Some(CheckedOutput {
        snapshot,
        canonical_path,
    }))
}

/// 重新核对记录和目标；仅删除记录中的原始路径，不沿符号链接删除其目标。
fn unlink_checked_output(
    checked: CheckedOutput,
    current: impl FnOnce() -> Result<OutputSnapshot, String>,
) -> Result<(), String> {
    let Some(path) = canonical_output(&checked.snapshot.path)? else {
        return Ok(());
    };
    if path != checked.canonical_path || current()? != checked.snapshot {
        return Err(UNVERIFIED_OUTPUT.into());
    }
    match std::fs::remove_file(&checked.snapshot.path) {
        Ok(()) => Ok(()),
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(err) => Err(format!("err_delete_file:{err}")),
    }
}

/// 仅允许按已完成任务删除输出文件；移除任务记录仍由原有独立命令负责。
#[tauri::command]
pub async fn delete_task_output_file(app: AppHandle, id: String) -> Result<(), String> {
    let scan_app = app.clone();
    let scan_id = id.clone();
    let deadline = Instant::now() + CHECK_TIMEOUT;
    // 路径检查可能涉及慢磁盘。超时的检查任务绝不会执行删除。
    let checked = tokio::time::timeout(
        CHECK_TIMEOUT,
        tokio::task::spawn_blocking(move || {
            let snapshot = read_output_snapshot(&scan_app, &scan_id)?;
            check_output_aliases(snapshot, deadline)
        }),
    )
    .await
    .map_err(|_| UNVERIFIED_OUTPUT.to_string())?
    .map_err(|e| format!("err_task:{e}"))??;
    let Some(checked) = checked else {
        return Ok(());
    };

    // 不在文件系统操作期间持有 SQLite 全局连接锁；删除前再次核对已完成记录。
    tokio::task::spawn_blocking(move || {
        unlink_checked_output(checked, || read_output_snapshot(&app, &id))
    })
    .await
    .map_err(|e| format!("err_task:{e}"))?
}

#[cfg(test)]
mod tests {
    use super::*;

    fn database() -> Connection {
        let conn = Connection::open_in_memory().unwrap();
        crate::db::schema::run_migrations(&conn).unwrap();
        conn
    }

    fn add(conn: &Connection, id: &str, path: &Path, status: &str) {
        conn.execute(
            "INSERT INTO tasks (id,url,title,status,output_file,created_at,params_json) \
             VALUES (?1,'test','test',?2,?3,0,'{}')",
            params![id, status, path.to_str().unwrap()],
        )
        .unwrap();
    }

    fn checked(conn: &Connection, id: &str) -> Result<Option<CheckedOutput>, String> {
        check_output_aliases(output_snapshot(conn, id)?, Instant::now() + CHECK_TIMEOUT)
    }

    #[test]
    fn shared_completed_output_is_preserved_and_record_only_removal_releases_reference() {
        let conn = database();
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("file");
        std::fs::write(&file, b"first").unwrap();
        add(&conn, "first", &file, "completed");
        add(&conn, "second", &file, "completed");
        assert_eq!(
            checked(&conn, "second").err().as_deref(),
            Some(SHARED_OUTPUT)
        );
        assert!(file.exists());
        // 用户只删除第二条任务记录后，第一条仍可正常显式删除文件。
        conn.execute("DELETE FROM tasks WHERE id = 'second'", [])
            .unwrap();
        let output = checked(&conn, "first").unwrap().unwrap();
        unlink_checked_output(output, || output_snapshot(&conn, "first")).unwrap();
        assert!(!file.exists());
    }

    #[test]
    fn missing_file_and_non_completed_task_are_handled_without_deleting_anything() {
        let conn = database();
        let dir = tempfile::tempdir().unwrap();
        add(&conn, "missing", &dir.path().join("missing"), "completed");
        assert!(checked(&conn, "missing").unwrap().is_none());
        let file = dir.path().join("active");
        std::fs::write(&file, b"active").unwrap();
        add(&conn, "active", &file, "downloading");
        assert_eq!(
            checked(&conn, "active").err().as_deref(),
            Some("err_task_not_found")
        );
        assert_eq!(std::fs::read(&file).unwrap(), b"active");
    }

    #[test]
    fn rechecks_references_before_removing_file() {
        let conn = database();
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("file");
        std::fs::write(&file, b"first").unwrap();
        add(&conn, "first", &file, "completed");
        let output = checked(&conn, "first").unwrap().unwrap();
        add(&conn, "second", &file, "completed");
        assert_eq!(
            unlink_checked_output(output, || output_snapshot(&conn, "first")).unwrap_err(),
            SHARED_OUTPUT
        );
        assert!(file.exists());
    }

    #[test]
    fn refuses_expired_check_and_propagates_unlink_failure() {
        let conn = database();
        let directory = tempfile::tempdir().unwrap();
        add(&conn, "directory", directory.path(), "completed");
        let snapshot = output_snapshot(&conn, "directory").unwrap();
        assert_eq!(
            check_output_aliases(snapshot, Instant::now())
                .err()
                .as_deref(),
            Some(UNVERIFIED_OUTPUT)
        );
        let output = checked(&conn, "directory").unwrap().unwrap();
        assert!(
            unlink_checked_output(output, || output_snapshot(&conn, "directory"))
                .unwrap_err()
                .starts_with("err_delete_file:")
        );
        assert!(directory.path().is_dir());
    }

    #[cfg(unix)]
    #[test]
    fn protects_symlink_alias_and_unlinks_single_symlink_itself() {
        let conn = database();
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("file");
        let link = dir.path().join("link");
        std::fs::write(&file, b"original").unwrap();
        std::os::unix::fs::symlink(&file, &link).unwrap();
        add(&conn, "file", &file, "completed");
        add(&conn, "link", &link, "completed");
        assert_eq!(checked(&conn, "file").err().as_deref(), Some(SHARED_OUTPUT));
        conn.execute("DELETE FROM tasks WHERE id = 'file'", [])
            .unwrap();
        let output = checked(&conn, "link").unwrap().unwrap();
        unlink_checked_output(output, || output_snapshot(&conn, "link")).unwrap();
        assert!(!link.exists());
        assert_eq!(std::fs::read(&file).unwrap(), b"original");
    }

    #[cfg(windows)]
    #[test]
    fn protects_case_alias_on_case_insensitive_filesystem() {
        let conn = database();
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("Original.mp4");
        let alias = dir.path().join("original.mp4");
        std::fs::write(&file, b"original").unwrap();
        if !alias.exists() {
            return; // 此目录启用了区分大小写。
        }
        add(&conn, "first", &file, "completed");
        add(&conn, "second", &alias, "completed");
        assert_eq!(
            checked(&conn, "first").err().as_deref(),
            Some(SHARED_OUTPUT)
        );
        assert_eq!(std::fs::read(&file).unwrap(), b"original");
    }
}
