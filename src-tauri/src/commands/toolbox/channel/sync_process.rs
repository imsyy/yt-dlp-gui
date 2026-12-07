//! Child-process diagnostics for streamed channel synchronization.

use std::io;
use std::process::ExitStatus;
use tokio::io::{AsyncRead, AsyncReadExt};

const STDERR_LIMIT: usize = 16 * 1024;

/// Drain the whole pipe, but retain only its tail. A noisy child must not block on stderr
/// or cause the GUI to store its entire output.
pub(super) async fn drain_stderr(mut pipe: impl AsyncRead + Unpin) -> io::Result<String> {
    let mut tail = Vec::with_capacity(STDERR_LIMIT);
    let mut buf = [0; 4096];
    loop {
        let size = pipe.read(&mut buf).await?;
        if size == 0 {
            return Ok(String::from_utf8_lossy(&tail).into_owned());
        }
        let overflow = (tail.len() + size).saturating_sub(STDERR_LIMIT);
        tail.drain(..overflow);
        tail.extend_from_slice(&buf[..size]);
    }
}

#[derive(Debug, PartialEq, Eq)]
pub(super) enum TabExit {
    Completed,
    MissingTab,
    Failed(String),
}

pub(super) fn classify_tab_exit(
    status: ExitStatus,
    stderr: &str,
    youtube_tab: Option<&str>,
    stopped_after_known_entries: bool,
) -> TabExit {
    if stopped_after_known_entries || status.success() {
        return TabExit::Completed;
    }

    let errors: Vec<_> = stderr
        .lines()
        .map(str::trim)
        .filter(|line| line.starts_with("ERROR:"))
        .collect();
    if let Some(tab) = youtube_tab {
        let missing = format!("This channel does not have a {tab} tab");
        if !errors.is_empty()
            && errors
                .iter()
                .all(|line| line.starts_with("ERROR: [youtube:tab]") && line.ends_with(&missing))
        {
            return TabExit::MissingTab;
        }
    }

    let diagnostic = if errors.is_empty() {
        stderr.trim().to_string()
    } else {
        errors.join("\n")
    };
    TabExit::Failed(if diagnostic.is_empty() {
        status.to_string()
    } else {
        diagnostic
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio::io::{duplex, AsyncWriteExt};

    #[tokio::test]
    async fn drains_output_larger_than_a_pipe_and_keeps_the_final_error() {
        let (reader, mut writer) = duplex(1024);
        let send = async move {
            writer.write_all(&vec![b'w'; 128 * 1024]).await.unwrap();
            writer.write_all(b"\nERROR: final diagnostic\n").await.unwrap();
        };
        let (tail, ()) = tokio::join!(drain_stderr(reader), send);
        let tail = tail.unwrap();
        assert_eq!(tail.len(), STDERR_LIMIT);
        assert!(tail.ends_with("ERROR: final diagnostic\n"));
    }

    #[cfg(unix)]
    #[test]
    fn distinguishes_missing_tabs_from_unrelated_and_intentional_exits() {
        use std::os::unix::process::ExitStatusExt;
        let failed = ExitStatus::from_raw(1 << 8);
        let missing = "ERROR: [youtube:tab] UCexample: This channel does not have a videos tab";
        let blocked = "ERROR: [youtube:tab] UCexample: HTTP Error 429";
        assert_eq!(classify_tab_exit(failed, missing, Some("videos"), false), TabExit::MissingTab);
        assert!(matches!(classify_tab_exit(failed, missing, None, false), TabExit::Failed(_)));
        assert!(matches!(classify_tab_exit(failed, blocked, Some("videos"), false), TabExit::Failed(_)));
        assert!(matches!(
            classify_tab_exit(failed, &format!("{blocked}\n{missing}"), Some("videos"), false),
            TabExit::Failed(_)
        ));
        assert_eq!(classify_tab_exit(failed, "", Some("videos"), true), TabExit::Completed);
        assert_eq!(classify_tab_exit(ExitStatus::from_raw(0), "", Some("videos"), false), TabExit::Completed);
    }
}
