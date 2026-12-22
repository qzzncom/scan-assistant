pub mod agent;
#[cfg(all(not(test), feature = "apple-host", target_os = "macos"))]
mod bridge;
pub mod geometry;
pub mod i18n;
pub mod model;
pub mod organizer;
pub mod screen;
pub mod storage;
#[cfg(test)]
mod tests;
#[cfg(all(not(test), feature = "apple-host", target_os = "macos"))]
mod ui;

pub const DEVELOPER_WEBSITE: &str = "https://qzzn.com/tools";

pub fn settings_home() -> Option<std::path::PathBuf> {
    use std::path::PathBuf;
    std::env::var_os("SCANNER_HOME")
        .map(PathBuf::from)
        .or_else(|| {
            let key = if cfg!(windows) {
                "LOCALAPPDATA"
            } else {
                "HOME"
            };
            std::env::var_os(key).map(|home| PathBuf::from(home).join(".document-camera-scanner"))
        })
}
