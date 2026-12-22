//! The app owns one opaque session on the main thread. No borrowed Swift
//! pointers are retained across calls. Only save_original runs off main.
use crate::{
    model::{Model, Settings, Status},
    screen::Screen,
    storage, ui,
};
use nsh_platform_macos::{AppView, objc2::rc::Retained};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    ffi::{CStr, CString, c_char, c_void},
    path::Path,
    rc::Rc,
};

pub struct Session {
    organizer: crate::organizer::Organizer,
    app: Option<Rc<AppView>>,
    model: Model,
    last: Option<Screen>,
    result: CString,
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn scanner_create(settings: *const c_char) -> *mut Session {
    let mut prefs = Settings::default();
    if !settings.is_null() {
        // Read known fields individually. One obsolete preference should not lose the rest.
        let mut clean = json!(prefs);
        if let Ok(Value::Object(map)) =
            serde_json::from_slice(unsafe { CStr::from_ptr(settings) }.to_bytes())
        {
            for (key, value) in map {
                if clean.get(&key).is_some() {
                    let mut candidate = clean.clone();
                    candidate[&key] = value;
                    if let Ok(next) = serde_json::from_value::<Settings>(candidate.clone()) {
                        prefs = next;
                        clean = candidate;
                    }
                }
            }
        }
    }
    prefs.normalize();
    Box::into_raw(Box::new(Session {
        app: None,
        organizer: Default::default(),
        model: Model {
            prefs,
            ..Model::default()
        },
        last: None,
        result: CString::default(),
    }))
}

impl Session {
    fn render(&mut self) {
        if let Some(app) = self.app.as_ref() {
            let next = self.model.screen();
            if self.last.as_ref() != Some(&next) && app.host().send("screen", json!(next)).is_ok() {
                self.last = Some(next);
            }
        }
    }
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn scanner_mount(ptr: *mut Session) -> *mut c_void {
    let Some(session) = (unsafe { ptr.as_mut() }) else {
        return std::ptr::null_mut();
    };
    if session.app.is_none() {
        session.app = Some(ui::create());
        session.render();
    }
    // AppView keeps its container alive until teardown.
    session
        .app
        .as_ref()
        .map(|v| Retained::as_ptr(&v.view()).cast_mut().cast())
        .unwrap_or_default()
}
#[derive(Deserialize)]
struct Event {
    name: String,
    #[serde(default)]
    value: Value,
    status: Status,
    now: f64,
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn scanner_send(ptr: *mut Session, event: *const c_char) -> *const c_char {
    let Some(session) = (unsafe { ptr.as_mut() }) else {
        return std::ptr::null();
    };
    if event.is_null() {
        return std::ptr::null();
    }
    let Ok(event) = serde_json::from_slice::<Event>(unsafe { CStr::from_ptr(event) }.to_bytes())
    else {
        return std::ptr::null();
    };
    session.model.status = event.status;
    let effect = session.model.dispatch(&event.name, &event.value, event.now);
    session.render();
    let m = &session.model;
    let reply = json!({"settings":m.prefs,"active":m.active,"remaining":m.remaining,"effect":effect,
                     "locked":m.locked(),"canChoose":m.can_choose(),"canPreview":m.can_preview(),
                     "canPrimary":m.can_primary(),"canExport":m.prefs.book() && m.status.can_export()});
    session.result = CString::new(reply.to_string()).unwrap_or_default();
    session.result.as_ptr()
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn scanner_destroy(ptr: *mut Session) {
    if !ptr.is_null() {
        let session = unsafe { Box::from_raw(ptr) };
        if let Some(app) = session.app {
            app.stop();
        }
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn scanner_save_raw(
    dir: *const c_char,
    bytes: *const u8,
    len: usize,
    pdf: bool,
) -> *mut c_char {
    if dir.is_null() || bytes.is_null() || len == 0 {
        return std::ptr::null_mut();
    }
    let path = Path::new(std::ffi::OsStr::new(
        unsafe { CStr::from_ptr(dir) }.to_str().unwrap_or(""),
    ));
    if !path.is_absolute() {
        return std::ptr::null_mut();
    }
    let data = unsafe { std::slice::from_raw_parts(bytes, len) };
    let response = match storage::save_original(path, data, pdf) {
        Ok(path) => format!(
            "+{}",
            path.file_name().unwrap_or_default().to_string_lossy()
        ),
        Err(err) => format!("-{err}"),
    };
    CString::new(response)
        .map(CString::into_raw)
        .unwrap_or_default()
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn scanner_free_string(text: *mut c_char) {
    if !text.is_null() {
        drop(unsafe { CString::from_raw(text) });
    }
}

use crate::agent::Agent;
#[unsafe(no_mangle)]
pub extern "C" fn scanner_agent_start() -> *mut Agent {
    Agent::start()
        .map(|x| Box::into_raw(Box::new(x)))
        .unwrap_or_default()
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn scanner_agent_pending(agent: &mut Agent) -> i32 {
    agent.pending().map_or(-1, |p| p as i32)
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn scanner_agent_prepare(
    agent: &mut Agent,
    state: *const c_char,
) -> *mut c_char {
    let snapshot =
        serde_json::from_slice(unsafe { CStr::from_ptr(state) }.to_bytes()).unwrap_or(Value::Null);
    let actions = agent.prepare(snapshot);
    CString::new(json!(actions).to_string()).unwrap().into_raw()
}
#[unsafe(no_mangle)]
pub extern "C" fn scanner_agent_finish(agent: &mut Agent) {
    agent.finish()
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn scanner_agent_stop(agent: *mut Agent) {
    drop(unsafe { Box::from_raw(agent) })
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn scanner_organize(
    session: &mut Session,
    input: *const c_char,
) -> *mut c_char {
    let Ok(req) = serde_json::from_slice::<Value>(unsafe { CStr::from_ptr(input) }.to_bytes())
    else {
        return std::ptr::null_mut();
    };
    let key = req["key"].as_str().unwrap_or_default();
    if key != "init" && !session.organizer.event(key, &req["value"]) {
        return std::ptr::null_mut();
    }
    let body = json!({"info":session.organizer.status(),"report":session.organizer.report});
    CString::new(body.to_string()).unwrap().into_raw()
}

#[unsafe(no_mangle)]
pub extern "C" fn scanner_language() -> *mut c_char {
    CString::new(crate::i18n::language()).unwrap().into_raw()
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn scanner_translate(key: *const c_char) -> *mut c_char {
    let key = unsafe { CStr::from_ptr(key) }.to_str().unwrap_or_default();
    crate::i18n::lookup(key)
        .map(|s| CString::new(s).unwrap().into_raw())
        .unwrap_or(std::ptr::null_mut())
}

#[unsafe(no_mangle)]
pub extern "C" fn scanner_language_options() -> *mut c_char {
    let state = json!({"selection":crate::i18n::preference(),"options":crate::i18n::options(),"website":crate::DEVELOPER_WEBSITE});
    CString::new(state.to_string()).unwrap().into_raw()
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn scanner_set_language(code: *const c_char) -> bool {
    unsafe { CStr::from_ptr(code) }
        .to_str()
        .is_ok_and(|s| crate::i18n::set_preference(s).is_ok())
}
