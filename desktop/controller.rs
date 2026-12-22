use crate::worker::Worker;
use base64::{Engine, engine::general_purpose::STANDARD};
use nsh_core::{
    TouchPhase,
    element::{open_path, set_clipboard_image},
};
use scan_assistant::i18n::tr;
use scan_assistant::trf;
use scan_assistant::{
    agent::Agent,
    geometry::Rect,
    model::{Model, Settings, Workflow},
    screen::Screen,
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{
    fs,
    path::{Path, PathBuf},
    time::{Instant, SystemTime, UNIX_EPOCH},
};

#[derive(Default, Serialize, Deserialize)]
#[serde(default)]
struct Setup {
    prefs: Settings,
    folder: Option<PathBuf>,
    camera: u32,
    turn: u8,
    rect: Rect,
    reset: Rect,
}
#[derive(Clone, PartialEq)]
pub struct Page {
    pub id: String,
    pub side: u32,
    pub raw: String,
    pub thumb: String,
}
pub struct Controller {
    pub model: Model,
    home: PathBuf,
    setup: Setup,
    start: Instant,
    worker: Option<Worker>,
    pub size: [f64; 2],
    pub preview: [f64; 2],
    origin: Option<([f64; 2], Rect, u8)>,
    outline: Vec<[f64; 2]>,
    pub live: String,
    pub proof: Option<String>,
    pub pages: Vec<Page>,
    dir: Option<PathBuf>,
    pdf: Option<PathBuf>,
    rescan: Option<String>,
    export_after_pause: bool,
    pub camera_panel: bool,
    pub agent: Option<Agent>,
    organizer: scan_assistant::organizer::Organizer,
    pub allow_images: bool,
    latest: Option<PathBuf>,
    pub source: Value,
    pub confirm_new: bool,
    pub failed: bool,
}
fn uri(v: &Value) -> String {
    format!("data:image/jpeg;base64,{}", v.as_str().unwrap_or(""))
}
fn show(path: &Path) {
    drop(open_path(path.to_owned()));
}
impl Controller {
    pub fn new(home: PathBuf) -> Self {
        let source = std::env::args_os()
            .nth(1)
            .map(PathBuf::from)
            .filter(|p| p.is_file());
        let mut controller = Self::with_source(home, source);
        if controller.setup.folder.is_none()
            && let Some(user) = std::env::home_dir()
        {
            let folder = user.join("Pictures").join("Scan Assistant");
            if fs::create_dir_all(&folder).is_ok() {
                controller.setup.folder = Some(folder);
                controller.refresh();
            }
        }
        controller
    }
    pub fn with_source(home: PathBuf, source: Option<PathBuf>) -> Self {
        let _ = fs::create_dir_all(&home);
        let mut setup: Setup = fs::read(home.join("settings.json"))
            .ok()
            .and_then(|s| serde_json::from_slice(&s).ok())
            .unwrap_or_default();
        setup.prefs.normalize();
        setup.turn %= 4;
        if !setup.rect.valid() {
            setup.rect = Rect::default()
        }
        if !setup.reset.valid() {
            setup.reset = Rect::default()
        }
        let mut model = Model {
            prefs: setup.prefs.clone(),
            ..Model::default()
        };
        model.status.phase = "idle".into();
        model.status.message = tr("正在启动本地相机组件…").into();
        let worker = Worker::start(&home)
            .map_err(|error| model.status.message = trf!("无法启动本地组件：{0}", error))
            .ok();
        let source = source
            .map(|p| json!(p))
            .unwrap_or_else(|| json!(setup.camera));
        let mut this = Self {
            start: Instant::now(),
            home,
            setup,
            model,
            size: [16., 9.],
            preview: [1., 1.],
            origin: None,
            outline: vec![],
            live: String::new(),
            proof: None,
            pages: vec![],
            dir: None,
            pdf: None,
            rescan: None,
            export_after_pause: false,
            camera_panel: false,
            agent: None,
            organizer: Default::default(),
            allow_images: false,
            latest: None,
            confirm_new: false,
            source,
            failed: worker.is_none(),
            worker,
        };
        this.refresh();
        this.request(json!({"cmd":"source","source":this.source,"cfg":this.config()}));
        this
    }
    fn refresh(&mut self) {
        self.model.status.organizer = self.organizer.status();
        let book = self.model.prefs.book();
        let folder = self
            .output()
            .and_then(|d| {
                d.file_name()
                    .map(|s| s.to_string_lossy().into_owned())
                    .or_else(|| Some(d.display().to_string()))
            })
            .unwrap_or_default();
        let white = self.reference(false).is_file();
        let flat = self.reference(true).is_file();
        let s = &mut self.model.status;
        s.folder = folder;
        s.has_selection = self.outline.len() >= 3;
        s.has_reference = white;
        s.has_flat = flat;
        s.count = self.pages.len();
        s.book_folder = book && self.dir.is_some();
        s.has_pdf = self.pdf.is_some();
        s.target = self
            .rescan
            .as_ref()
            .and_then(|id| self.pages.iter().position(|p| &p.id == id))
            .map(|i| trf!("重扫第 {0} 页，请放回原位", i + 1))
            .unwrap_or_default();
    }
    fn output(&self) -> Option<&Path> {
        if self.model.prefs.book() && self.dir.is_some() {
            self.dir.as_deref()
        } else {
            self.setup.folder.as_deref()
        }
    }
    fn reference(&self, flat: bool) -> PathBuf {
        self.home.join(format!(
            "{}-{}.jpg",
            if flat { "flat" } else { "white" },
            self.source
                .as_u64()
                .map(|n| n.to_string())
                .unwrap_or_else(|| "image".into())
        ))
    }
    fn save(&mut self) {
        self.setup.prefs = self.model.prefs.clone();
        if fs::write(
            self.home.join("settings.json"),
            json!(self.setup).to_string(),
        )
        .is_err()
        {
            self.model.status.message = tr("设置保存失败").into()
        }
    }
    fn request(&self, v: Value) {
        if let Some(w) = &self.worker {
            w.send(v)
        }
    }
    fn aspect(&self) -> f64 {
        if !self.model.prefs.lock {
            0.
        } else if self.model.prefs.orientation == "portrait" {
            210. / 297.
        } else {
            297. / 210.
        }
    }
    fn rect(&self) -> Rect {
        self.setup.rect.fit(self.size, self.aspect())
    }
    fn config(&self) -> Value {
        json!({"prefs":self.model.prefs,"turn":self.setup.turn,"box":self.rect().as_array(),"outline":self.outline,
            "reference":self.reference(false),"flat":self.model.status.has_flat.then(||self.reference(true))})
    }
    fn configure(&self) {
        self.request(json!({"cmd":"configure","cfg":self.config()}))
    }
    fn order(&mut self) {
        if let Some(dir) = &self.dir {
            let entries: Vec<_> = self
                .pages
                .iter()
                .map(|p| json!({"page":format!("{}.jpg",p.id),"original":format!("原片/{}",p.raw)}))
                .collect();
            if let Err(e) = fs::write(dir.join("页序.json"), json!(entries).to_string()) {
                self.model.status.book_message = e.to_string();
            }
        }
        self.pdf = None;
    }
    fn export(&mut self) {
        let Some(dir) = &self.dir else { return };
        if self.pages.is_empty() {
            self.model.status.book_message = tr("没有可导出的页面").into();
            return;
        }
        self.model.status.phase = "exporting".into();
        self.model.status.book_message = tr("正在导出…").into();
        self.model.status.progress = 0.;
        let pages: Vec<_> = self
            .pages
            .iter()
            .map(|p| dir.join(format!("{}.jpg", p.id)))
            .collect();
        self.request(json!({"cmd":"export","pages":pages}));
    }
    pub fn choose(&mut self, folder: bool, path: PathBuf) {
        if folder && self.model.can_choose() {
            self.setup.folder = Some(path);
            self.save();
            self.refresh();
        } else if !folder && !self.model.locked() {
            self.action("source", json!(path));
        }
    }
    pub fn action(&mut self, name: &str, value: Value) {
        if name == "language" {
            if scan_assistant::i18n::set_preference(value.as_str().unwrap_or_default()).is_ok() {
                self.request(json!({"cmd":"language", "code":scan_assistant::i18n::language()}));
                if !self.model.status.ready && !self.failed {
                    self.model.status.message = tr("未发现摄像头，请切换设备或打开图片").into();
                }
            } else {
                self.model.status.message = tr("设置保存失败").into();
            }
            return;
        }
        if name.starts_with("organize") {
            match name {
                "organizeOpen" | "organizeShow" => {
                    if let Some(report) = &self.organizer.report {
                        show(if name == "organizeOpen" {
                            report
                        } else {
                            report.parent().unwrap()
                        })
                    }
                }
                "organizeReset" => {
                    self.organizer.event("organizeFolder", &Value::Null);
                }
                "organize" if !self.model.locked() => {
                    let mut job = if value.is_object() { value } else { json!({}) };
                    job["book"] = json!(self.model.prefs.book());
                    if let Some(dir) = &self.dir {
                        job["files"] = json!(
                            self.pages
                                .iter()
                                .map(|p| dir.join(format!("{}.jpg", p.id)))
                                .collect::<Vec<_>>()
                        );
                    }
                    self.organizer.event(name, &job);
                }
                "organizeApply" if !self.model.locked() && !self.model.prefs.book() => {
                    let best = self.model.status.organizer["summary"]["best"].clone();
                    if best.is_object() {
                        self.action("white", json!("whiteEstimated"));
                        self.action("tone", best["tone"].clone());
                        self.action("strength", best["strength"].clone());
                        self.model.status.message = tr("已采用背景估计净白参数").into()
                    }
                }
                "organizeAuto" | "organizeFolder" | "organizeTask" => {
                    self.organizer.event(name, &value);
                }
                _ => {}
            }
            self.refresh();
            return;
        }
        if name == "mcpControl" {
            self.allow_images = false;
            if self.agent.take().is_none() {
                match Agent::start() {
                    Ok(agent) => self.agent = Some(agent),
                    Err(e) => self.model.status.message = trf!("无法打开 MCP：{0}", e),
                }
            }
            return;
        }
        if name == "mcpImages" && self.agent.is_some() {
            self.allow_images = !self.allow_images;
            return;
        }
        let now = self.start.elapsed().as_secs_f64();
        let before = self.model.prefs.clone();
        let old_rect = self.rect();
        let effect = self.model.dispatch(name, &value, now);
        if name == "tick" && effect.is_empty() {
            return;
        }
        if !self.model.locked() {
            match name {
                "source" => {
                    self.source = value.clone();
                    if let Some(n) = value.as_u64() {
                        self.setup.camera = n as u32;
                        self.save();
                    }
                    self.live.clear();
                    self.proof = None;
                    self.model.status.ready = false;
                    self.model.status.message = tr("正在打开设备或图片…").into();
                    self.refresh();
                    self.request(json!({"cmd":"source","source":value,"cfg":self.config()}));
                }
                "control" => self.request(value.clone()),
                "cameraPanel" => self.camera_panel = !self.camera_panel,
                "back" => self.proof = None,
                "cancelNew" => self.confirm_new = false,
                _ => {}
            }
        }
        if name == "page"
            && let Some(i) = value.as_u64()
            && (1..=self.pages.len()).contains(&(i as usize))
        {
            self.model.status.selected = i as usize;
        }
        if before != self.model.prefs {
            if before.lock && !self.model.prefs.lock {
                self.setup.rect = old_rect;
            }
            self.proof = None;
            self.confirm_new = false;
            self.save();
            self.refresh();
            self.configure();
        }
        let i = self.model.status.selected.saturating_sub(1);
        match effect {
            "capture" | "preview" | "calibrateFlat" | "calibrateWhite" => {
                self.proof = None;
                self.model.status.busy = true;
                self.model.status.message = tr("正在处理…").into();
                self.request(json!({"cmd":effect,"cfg":self.config(),"folder":self.setup.folder,"path":self.reference(effect=="calibrateFlat")}));
            }
            "rotate" => {
                self.setup.turn = (self.setup.turn + 1) % 4;
                self.setup.rect = self.setup.rect.rotate();
                self.setup.reset = self.setup.reset.rotate();
                self.size.swap(0, 1);
                for pt in &mut self.outline {
                    *pt = [1. - pt[1], pt[0]];
                }
                self.proof = None;
                self.save();
                self.configure();
            }
            "clear" => {
                self.outline.clear();
                self.configure();
            }
            "setDefault" => {
                self.setup.reset = self.rect();
                self.save();
                self.model.status.message = tr("已记住当前选框").into();
            }
            "reset" => {
                self.setup.rect = self.setup.reset;
                self.save();
                self.configure();
            }
            "openFolder" => {
                if let Some(d) = self.output() {
                    show(d)
                }
            }
            "clearMessage" => self.model.status.message = String::new(),
            "restored" => self.model.status.message = tr("已恢复上次的裁切方式").into(),
            "started" => self.model.status.message = tr("定时连拍中").into(),
            "stopped" => self.model.status.message = tr("已停止连拍").into(),
            "startBook" => {
                if self.dir.is_none() {
                    let Some(folder) = &self.setup.folder else {
                        return;
                    };
                    let dir = folder.join(format!(
                        "连扫-{}",
                        SystemTime::now()
                            .duration_since(UNIX_EPOCH)
                            .unwrap_or_default()
                            .as_millis()
                    ));
                    if let Err(err) = fs::create_dir(&dir) {
                        self.model.status.message = err.to_string();
                        return;
                    }
                    self.dir = Some(dir);
                }
                self.model.status.phase = "loading".into();
                self.model.status.book_message = tr("正在加载连扫模型…").into();
                let side = self
                    .pages
                    .iter()
                    .find(|p| Some(&p.id) == self.rescan.as_ref())
                    .map(|p| p.side);
                self.request(json!({"cmd":"startBook","cfg":self.config(),"folder":self.dir,"target":self.rescan,"side":side}));
            }
            "pause" | "export" | "rescan" => {
                if effect == "rescan" {
                    self.rescan = Some(self.pages[i].id.clone());
                }
                if self.model.status.phase == "scanning" {
                    self.export_after_pause = effect == "export";
                    self.model.status.phase = "draining".into();
                    self.model.status.book_message = tr("正在保存已抓拍的页面…").into();
                    self.request(json!({"cmd":"pause"}));
                } else if effect == "export" {
                    self.export();
                }
            }
            "cancelRescan" => self.rescan = None,
            "previous" | "next" => {
                let j = if effect == "previous" { i - 1 } else { i + 1 };
                self.pages.swap(i, j);
                self.model.status.selected = j + 1;
                self.order();
            }
            "openPage" => {
                if let Some(dir) = &self.dir {
                    show(&dir.join(format!("{}.jpg", self.pages[i].id)))
                }
            }
            "openPdf" => {
                if let Some(pdf) = &self.pdf {
                    show(pdf)
                }
            }
            "remove" => {
                self.model.status.removing = true;
                self.request(json!({"cmd":"remove","id":self.pages[i].id}));
            }
            "newBook" => {
                if self.pages.is_empty() || self.pdf.is_some() || self.confirm_new {
                    self.request(json!({"cmd":"newBook"}));
                    self.dir = None;
                    self.pages.clear();
                    self.rescan = None;
                    self.pdf = None;
                    self.confirm_new = false;
                    self.model.status.phase = "idle".into();
                    self.model.status.selected = 0;
                    self.model.status.message = tr("上次扫描已保留在原文件夹").into();
                } else {
                    self.confirm_new = true;
                    self.model.status.book_message =
                        tr("尚未导出最新 PDF。再次点击新建将结束本次连扫，图片会保留。").into();
                }
            }
            _ => {}
        }
        self.refresh();
    }

    fn poll_agent(&mut self) -> bool {
        let Some(agent) = self.agent.as_mut() else {
            return false;
        };
        let Some(page) = agent.pending() else {
            return false;
        };
        let mut snapshot = json!(self.model.status);
        snapshot["settings"] = json!(self.model.prefs);
        snapshot["active"] = json!(self.model.active);
        snapshot["remaining"] = json!(self.model.remaining);
        snapshot["allowImages"] = json!(self.allow_images);
        snapshot["modal"] = json!(self.confirm_new || self.failed);
        snapshot["resolution"] = json!(self.size);
        snapshot["pdf"] = json!(
            self.pdf
                .as_deref()
                .and_then(Path::file_name)
                .and_then(|s| s.to_str())
        );
        snapshot["lastCapture"] = json!(
            self.latest
                .as_deref()
                .and_then(Path::file_name)
                .and_then(|s| s.to_str())
        );
        let path = if page == 0 {
            self.latest.clone()
        } else {
            self.pages
                .get(page - 1)
                .and_then(|p| self.dir.as_ref().map(|d| d.join(format!("{}.jpg", p.id))))
        };
        snapshot["reviewFile"] = json!(path);
        let actions = agent.prepare(snapshot);
        let changed = !actions.is_empty();
        for (name, value) in actions {
            self.action(&name, value)
        }
        if let Some(agent) = self.agent.as_mut() {
            agent.finish()
        }
        changed
    }
    pub fn poll(&mut self) -> bool {
        let mut changed = self.organizer.event("poll", &Value::Null);
        for _ in 0..16 {
            let Some(v) = self.worker.as_ref().and_then(|w| w.rx.try_recv().ok()) else {
                break;
            };
            let msg = v["message"].as_str().unwrap_or("").to_string();
            let s = &mut self.model.status;
            let kind = v["type"].as_str().unwrap_or("");
            if kind == "frame" {
                self.live = uri(&v["image"]);
                let size =
                    serde_json::from_value::<[f64; 2]>(v["size"].clone()).unwrap_or(self.size);
                if !s.ready || size != self.size {
                    s.ready = true;
                    s.message = String::new();
                    self.size = size;
                    self.configure();
                    changed = true;
                }
                continue;
            }
            changed = true;
            match kind {
                "saved" | "proof" => {
                    s.busy = false;
                    s.message = msg;
                    if let Some(file) = v["path"].as_str() {
                        self.latest = Some(PathBuf::from(file));
                        self.organizer.event("saved", &json!(file));
                    }
                    if kind == "proof" {
                        self.proof = Some(uri(&v["image"]));
                    }
                    if self.model.prefs.copy_after_capture
                        && self.model.prefs.workflow == Workflow::Single
                        && let Some(path) = v["path"].as_str()
                        && let Ok(bytes) = fs::read(path)
                    {
                        set_clipboard_image(format!(
                            "data:image/jpeg;base64,{}",
                            STANDARD.encode(bytes)
                        ));
                    }
                    self.model.dispatch(
                        "finished",
                        &Value::Null,
                        self.start.elapsed().as_secs_f64(),
                    );
                }
                "scanning" => s.phase = "scanning".into(),
                "preview" => {
                    if s.phase == "scanning" {
                        s.book_message = msg;
                        s.pending = v["pending"].as_u64().unwrap_or(0) as usize;
                    }
                }
                "complete" => {
                    s.book_message = msg;
                    if v["replaced"] == true {
                        self.rescan = None;
                    }
                }
                "page" => {
                    let page = Page {
                        id: v["id"].as_str().unwrap_or("").into(),
                        side: v["side"].as_u64().unwrap_or(0) as u32,
                        thumb: uri(&v["thumb"]),
                        raw: v["raw"].as_str().unwrap_or("").into(),
                    };
                    if let Some(dir) = &self.dir {
                        self.organizer
                            .event("pageSaved", &json!(dir.join(format!("{}.jpg", page.id))));
                    }
                    if let Some(i) = self.pages.iter().position(|p| p.id == page.id) {
                        self.pages[i] = page;
                        s.selected = i + 1;
                    } else {
                        self.pages.push(page);
                        s.selected = self.pages.len();
                    }
                    self.order();
                }
                "removed" => {
                    s.removing = false;
                    self.pages.retain(|p| v["id"] != p.id);
                    s.selected = s.selected.min(self.pages.len());
                    self.order();
                }
                "paused" => {
                    s.phase = "paused".into();
                    s.pending = 0;
                    s.book_message = trf!("已暂停 · 已保存 {0} 页", self.pages.len());
                    if self.export_after_pause {
                        self.export_after_pause = false;
                        self.export();
                    }
                }
                "pdf" => {
                    s.phase = "paused".into();
                    s.book_message = msg;
                    self.pdf = v["path"].as_str().map(PathBuf::from);
                }
                "progress" => {
                    s.progress =
                        v["index"].as_f64().unwrap_or(0.) / v["total"].as_f64().unwrap_or(1.);
                }
                "exited" | "offline" | "error" => {
                    s.message = msg.clone();
                    s.book_message = msg;
                    s.busy = false;
                    s.removing = false;
                    self.export_after_pause = false;
                    if kind != "error" {
                        s.ready = false;
                        self.live.clear();
                    }
                    if kind == "exited" {
                        self.failed = true;
                        self.proof = None;
                    }
                    if s.phase == "loading" && self.pages.is_empty() {
                        s.phase = "idle".into();
                        self.dir = None;
                    } else if kind == "exited" && s.phase != "idle" {
                        s.phase = "disconnected".into();
                    } else if matches!(s.phase.as_str(), "loading" | "exporting") {
                        s.phase = "paused".into();
                    }
                    self.model.dispatch("stop", &Value::Null, 0.);
                }
                "notice" => s.message = msg,
                _ => {}
            }
        }
        if self.model.active {
            let previous = self.model.remaining;
            self.action("tick", Value::Null);
            changed |= previous != self.model.remaining;
        }
        if changed {
            self.refresh();
        }
        self.poll_agent() || changed
    }
    pub fn screen(&self) -> Screen {
        let mut s = self.model.screen();
        if self.model.active && !self.model.status.busy {
            s.note = trf!("{0} 秒后拍摄", self.model.remaining);
        }
        if self.model.prefs.book() && !self.pages.is_empty() {
            s.note = trf!("已收录 {0} 页 · {1}", self.pages.len(), s.note);
        }
        if self.proof.is_some() {
            s.note = tr("处理效果预览 · 点击画面返回").into();
        }
        if self.failed {
            s.note = self.model.status.message.clone();
        }
        s
    }
    pub fn touch(&mut self, phase: TouchPhase, x: f64, y: f64) {
        if self.proof.is_some() {
            if phase == TouchPhase::End {
                self.proof = None;
            }
            return;
        }
        if self.model.locked() || self.model.prefs.book() {
            return;
        }
        let scale = (self.preview[0] / self.size[0]).min(self.preview[1] / self.size[1]);
        let (w, h) = (scale * self.size[0], scale * self.size[1]);
        if w < 1. || h < 1. {
            return;
        }
        let pt = [
            (x - (self.preview[0] - w) / 2.) / w,
            (y - (self.preview[1] - h) / 2.) / h,
        ];
        if phase == TouchPhase::Start && pt.iter().any(|p| !(0.0..=1.0).contains(p)) {
            return;
        }
        let pt = pt.map(|v| v.clamp(0., 1.));
        if self.model.prefs.crop() == "manual" {
            if phase == TouchPhase::Start {
                let r = self.rect();
                let mut code = 0;
                for (idx, (a, b)) in [
                    (r.x, r.y),
                    (r.x + r.w, r.y),
                    (r.x, r.y + r.h),
                    (r.x + r.w, r.y + r.h),
                ]
                .iter()
                .enumerate()
                {
                    if ((a - pt[0]) * w).hypot((b - pt[1]) * h) < 19. {
                        code = idx as u8 + 1;
                        break;
                    }
                }
                if code == 0
                    && !(pt[0] >= r.x && pt[0] <= r.x + r.w && pt[1] >= r.y && pt[1] <= r.y + r.h)
                {
                    return;
                }
                self.origin = Some((pt, r, code));
            }
            if let Some((start, r, code)) = self.origin {
                self.setup.rect = r.drag(
                    [w, h],
                    [(pt[0] - start[0]) * w, (pt[1] - start[1]) * h],
                    code,
                    self.aspect(),
                );
            }
            if matches!(phase, TouchPhase::End | TouchPhase::Cancel) {
                self.origin = None;
                self.save();
            }
        } else if self.model.prefs.crop() == "freehand" {
            if phase == TouchPhase::Start {
                self.outline.clear();
            }
            if self.outline.len() < 1024 {
                self.outline.push(pt);
            }
            if phase == TouchPhase::Cancel {
                self.outline.clear();
            }
        } else {
            return;
        }
        self.refresh();
        self.configure();
    }
}
