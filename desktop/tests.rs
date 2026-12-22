use super::controller::Controller;
use serde_json::json;
use std::{
    fs,
    path::PathBuf,
    thread,
    time::{Duration, Instant},
};

fn wait_for(c: &mut Controller, until: impl Fn(&Controller) -> bool) {
    let start = Instant::now();
    loop {
        c.poll();
        if until(c) {
            break;
        }
        assert!(
            !c.failed && start.elapsed() < Duration::from_secs(65),
            "{} {}",
            c.model.status.message,
            c.model.status.book_message
        );
        thread::sleep(Duration::from_millis(40));
    }
}

/// Replay a user-supplied 4K frame, never open a hardware camera.
#[test]
#[ignore = "requires SCANNER_FIXTURE, local models and the worker environment"]
fn offline_session() {
    let source = PathBuf::from(std::env::var_os("SCANNER_FIXTURE").expect("SCANNER_FIXTURE"));
    assert!(source.is_file());
    let root = std::env::temp_dir().join(format!(
        "scanner-replay-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_micros()
    ));
    fs::create_dir(&root).unwrap();
    let mut c = Controller::with_source(root.clone(), Some(source));
    wait_for(&mut c, |c| c.model.status.ready);
    c.choose(true, root.clone());
    c.action("crop", json!("manual"));
    c.action("lock", json!(true));
    // Replaying a local fixture must never overwrite the user's clipboard.
    c.action("copy", json!(false));
    c.action("pdf", json!(true));
    c.action("primary", json!(true));
    wait_for(&mut c, |c| !c.model.status.busy);
    for name in ["原片/0001.jpg", "0001.jpg", "0001.pdf"] {
        assert!(
            root.join(name).is_file(),
            "missing {name}: {}",
            c.model.status.message
        );
    }
    c.action("workflow", json!("book"));
    for _ in 0..3 {
        c.action("rotate", json!(true));
    }
    c.action("primary", json!(true));
    wait_for(&mut c, |c| !c.pages.is_empty());
    c.action("export", json!(true));
    wait_for(&mut c, |c| c.model.status.has_pdf);
    assert_eq!(c.pages.len(), 1);
    assert!(
        c.model.status.book_message == scan_assistant::trf!("已导出 {0} 页，OCR 处理 {1} 页", 1, 1),
        "{}",
        c.model.status.book_message
    );
    c.action("remove", json!(true));
    wait_for(&mut c, |c| c.pages.is_empty());
    drop(c);
    fs::remove_dir_all(root).unwrap();
}

/// Exercise the real shared child process using a disposable image folder.
/// Run with SCANNER_PYTHON set to the app's development environment.
#[test]
#[ignore = "needs the bundled Python dependencies"]
fn organize_fixture() {
    let root = std::env::temp_dir().join(format!(
        "scan-organize-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_micros()
    ));
    fs::create_dir(&root).unwrap();
    let page = root.join("001.jpg");
    image::RgbImage::from_pixel(500, 700, image::Rgb([237u8; 3]))
        .save(&page)
        .unwrap();
    let mut c = Controller::with_source(root.clone(), Some(page.clone()));
    wait_for(&mut c, |c| c.model.status.ready);
    c.action("organizeFolder", json!(root));
    c.action("organizeTask", json!("tune"));
    c.action("organize", json!(true));
    assert_eq!(c.model.status.organizer["running"], true);
    wait_for(&mut c, |c| c.model.status.organizer["running"] == false);
    assert_eq!(
        c.model.status.organizer["hasReport"], true,
        "{}",
        c.model.status.organizer
    );
    c.action("organizeApply", json!(true));
    assert_eq!(c.model.prefs.enhancement, "whiteEstimated");
    assert_eq!(
        c.model.prefs.whitening_strength * 100.,
        c.model.status.organizer["summary"]["best"]["strength"]
            .as_f64()
            .unwrap()
    );
    c.action("organizeReset", json!(true));
    assert_eq!(c.model.status.organizer["external"], 0);
    fs::write(root.join("页序.json"), r#"[{"page":"../outside.jpg"}]"#).unwrap();
    c.action("organizeFolder", json!(root));
    assert_eq!(c.model.status.organizer["external"], 0);
    drop(c);
    fs::remove_dir_all(root).unwrap();
}
