use crate::{
    model::{Model, Status, Workflow},
    storage,
};
use serde_json::{Value, json};
use std::fs;

fn ready() -> Model {
    Model {
        status: Status {
            ready: true,
            phase: "idle".into(),
            folder: "扫描".into(),
            ..Status::default()
        },
        ..Model::default()
    }
}
#[test]
fn single_capture_copies_by_default_and_respects_a_saved_opt_out() {
    let mut model = ready();
    assert!(model.prefs.copy_after_capture);
    model.prefs = serde_json::from_value(json!({"workflow": "single"})).unwrap();
    assert!(model.prefs.copy_after_capture);
    model.dispatch("copy", &json!(false), 0.);
    let saved = json!(model.prefs);
    assert_eq!(saved["copyAfterCapture"], false);
    model.prefs = serde_json::from_value(saved).unwrap();
    model.dispatch("workflow", &json!("timed"), 0.);
    model.dispatch("workflow", &json!("single"), 0.);
    assert!(!model.prefs.copy_after_capture);
}

#[test]
fn timer_waits_for_completion_and_never_catches_up() {
    let mut m = ready();
    m.dispatch("workflow", &json!("timed"), 0.);
    m.dispatch("seconds", &json!(3), 0.);
    assert_eq!(m.dispatch("primary", &Value::Null, 0.), "started");
    assert!(m.locked());
    m.dispatch("workflow", &json!("single"), 1.);
    assert_eq!(m.prefs.workflow, Workflow::Timed);
    assert_eq!(m.dispatch("tick", &Value::Null, 2.99), "");
    assert_eq!(m.dispatch("tick", &Value::Null, 3.), "capture");
    assert_eq!(m.dispatch("tick", &Value::Null, 33.), "");
    m.dispatch("finished", &Value::Null, 35.);
    assert_eq!(m.dispatch("tick", &Value::Null, 37.), "");
    assert_eq!(m.dispatch("tick", &Value::Null, 38.), "capture");
    m.dispatch("stop", &Value::Null, 38.);
    m.dispatch("finished", &Value::Null, 39.);
    assert!(!m.active);
    assert_eq!(m.dispatch("tick", &Value::Null, 60.), "");
}
#[test]
fn no_capture_without_ready_device_selection_and_reference() {
    let mut m = ready();
    m.dispatch("crop", &json!("freehand"), 0.);
    assert!(!m.can_preview());
    m.status.has_selection = true;
    m.dispatch("white", &json!("whiteReference"), 0.);
    assert!(!m.can_preview());
    assert_eq!(
        m.dispatch("calibrateWhite", &Value::Null, 0.),
        "calibrateWhite"
    );
    m.status.has_reference = true;
    assert!(m.can_preview());
    m.status.folder.clear();
    assert!(!m.can_primary());
    assert!(m.can_preview());
    m.status.ready = false;
    assert!(!m.can_preview());
}
#[test]
fn in_flight_capture_locks_camera_settings_and_rejects_second_click() {
    let mut m = ready();
    assert_eq!(m.dispatch("primary", &Value::Null, 0.), "capture");
    m.status.busy = true;
    for event in [
        "primary",
        "preview",
        "rotate",
        "chooseFolder",
        "camera",
        "workflow",
        "crop",
        "white",
    ] {
        assert_eq!(m.dispatch(event, &json!("manual"), 0.), "");
    }
    assert_eq!(m.prefs.crop(), "automatic");
    assert!(!m.can_choose());
}
#[test]
fn paper_crop_and_whitening_profiles_are_preserved() {
    let mut m = ready();
    m.dispatch("crop", &json!("manual"), 0.);
    m.dispatch("crop", &json!("full"), 0.);
    assert_eq!(
        m.dispatch("white", &json!("whiteEstimated"), 0.),
        "restored"
    );
    assert_eq!(m.prefs.crop(), "manual");
    m.dispatch("strength", &json!(34), 0.);
    m.dispatch("style", &json!("none"), 0.);
    m.dispatch("style", &json!("white"), 0.);
    assert_eq!(m.prefs.enhancement, "whiteEstimated");
    assert_eq!(m.prefs.whitening_strength, 0.35);
    assert_eq!(m.prefs.smart_strength, 0.7);
}
#[test]
fn book_controls_obey_worker_state() {
    let mut m = ready();
    m.dispatch("workflow", &json!("book"), 0.);
    assert_eq!(m.dispatch("primary", &Value::Null, 0.), "startBook");
    m.status.phase = "scanning".into();
    assert_eq!(m.dispatch("primary", &Value::Null, 0.), "pause");
    assert_eq!(m.dispatch("export", &Value::Null, 0.), "");
    m.status.selected = 1;
    m.status.count = 2;
    assert_eq!(m.dispatch("previous", &Value::Null, 0.), "");
    assert_eq!(m.dispatch("next", &Value::Null, 0.), "next");
    assert_eq!(m.dispatch("export", &Value::Null, 0.), "export");
    assert_eq!(m.dispatch("rescan", &Value::Null, 0.), "rescan");
    m.status.target = "1".into();
    assert_eq!(m.dispatch("remove", &Value::Null, 0.), "");
    m.status.phase = "exporting".into();
    assert!(!m.can_primary());
    m.status.phase = "paused".into();
    assert_eq!(m.dispatch("cancelRescan", &Value::Null, 0.), "cancelRescan");
}
#[test]
fn screens_have_unique_keys_and_expose_only_relevant_actions() {
    let mut m = ready();
    for mode in ["single", "timed", "book"] {
        m.dispatch("workflow", &json!(mode), 0.);
        let screen = m.screen();
        let mut keys = std::collections::HashSet::new();
        for row in screen
            .sections
            .iter()
            .flat_map(|s| s.rows.iter())
            .chain(&screen.buttons)
        {
            for control in &row.controls {
                assert!(keys.insert(control["id"].as_str().unwrap()));
            }
        }
        assert_eq!(keys.contains("copy"), mode == "single");
        assert_eq!(keys.contains("seconds"), mode == "timed");
        assert_eq!(keys.contains("layout"), mode == "book");
        assert!(keys.contains("primary"));
    }
}
#[test]
fn original_reservation_respects_outputs_and_concurrent_saves() {
    let dir = std::env::temp_dir().join(format!(
        "scanner-{}-{:?}",
        std::process::id(),
        std::time::SystemTime::now()
    ));
    fs::create_dir(&dir).unwrap();
    fs::write(dir.join("0001.jpg"), b"old").unwrap();
    fs::write(dir.join("0002.pdf"), b"old").unwrap();
    std::thread::scope(|scope| {
        for i in 0..6 {
            let dir = &dir;
            scope.spawn(move || {
                storage::save_original(dir, &[i], true).unwrap();
            });
        }
    });
    assert_eq!(fs::read(dir.join("0001.jpg")).unwrap(), b"old");
    let mut ids = (3..=8)
        .map(|n| fs::read(dir.join(format!("原片/{n:04}.jpg"))).unwrap()[0])
        .collect::<Vec<_>>();
    ids.sort();
    assert_eq!(ids, vec![0, 1, 2, 3, 4, 5]);
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn single_and_timed_offer_smart_flattening_directly() {
    let mut m = ready();
    for workflow in ["single", "timed"] {
        m.dispatch("workflow", &json!(workflow), 0.);
        m.dispatch("crop", &json!("manual"), 0.);
        m.dispatch("style", &json!("none"), 0.);
        let screen = m.screen();
        let style = screen
            .sections
            .iter()
            .flat_map(|s| &s.rows)
            .find(|r| r.key == "style")
            .unwrap();
        assert_eq!(style.controls[0]["items"][0][0], "smartPage");
        m.dispatch("style", &json!("smartPage"), 0.);
        assert!(m.prefs.smart());
        assert_eq!(m.prefs.crop(), "manual");
    }
}

#[test]
fn quick_start_keeps_fine_tuning_and_tools_optional() {
    let mut m = ready();
    let visible = |model: &Model, key: &str| {
        model
            .screen()
            .sections
            .iter()
            .flat_map(|s| &s.rows)
            .any(|r| r.key == key)
    };
    assert!(m.can_primary() && m.prefs.smart());
    assert_eq!(m.prefs.crop(), "automatic");
    assert!(visible(&m, "style") && visible(&m, "advanced") && visible(&m, "tools"));
    assert!(!visible(&m, "tone") && !visible(&m, "strength") && !visible(&m, "organizeTask"));
    m.dispatch("advanced", &Value::Null, 0.);
    assert!(visible(&m, "tone") && visible(&m, "strength"));
    m.dispatch("advanced", &Value::Null, 0.);
    m.dispatch("style", &json!("whiteReference"), 0.);
    assert!(visible(&m, "calibrateWhite"));
    m.dispatch("tools", &Value::Null, 0.);
    assert!(visible(&m, "organizeTask"));
}
