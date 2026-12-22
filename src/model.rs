//! Main-thread reducer. Hardware and worker observations arrive as snapshots.
//! Menu commands, native controls, and the timer go through the same guards.
use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Workflow {
    #[default]
    Single,
    Timed,
    Book,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(default, rename_all = "camelCase")]
pub struct Settings {
    pub workflow: Workflow,
    pub seconds: u32,
    pub book_layout: String,
    pub book_color: String,
    pub crop_enabled: bool,
    pub crop_algorithm: String,
    #[serde(rename = "lockManualCropToA4")]
    pub lock: bool,
    #[serde(rename = "manualCropA4Orientation")]
    pub orientation: String,
    pub enhancement: String,
    pub last_whitening: String,
    pub whitening_strength: f64,
    pub whitening_tone: String,
    pub smart_strength: f64,
    pub smart_tone: String,
    pub smart_flatten: bool,
    #[serde(rename = "smartPDF")]
    pub pdf: bool,
    pub copy_after_capture: bool,
    pub text_deskew: bool,
    pub flat_enabled: bool,
}
impl Default for Settings {
    fn default() -> Self {
        Self {
            workflow: Workflow::Single,
            seconds: 5,
            book_layout: "auto".into(),
            book_color: "gray".into(),
            crop_enabled: true,
            crop_algorithm: "automatic".into(),
            lock: false,
            orientation: "portrait".into(),
            enhancement: "smartPage".into(),
            last_whitening: "smartPage".into(),
            whitening_strength: 0.5,
            whitening_tone: "soft".into(),
            smart_strength: 0.7,
            smart_tone: "strong".into(),
            smart_flatten: true,
            pdf: false,
            copy_after_capture: true,
            text_deskew: true,
            flat_enabled: true,
        }
    }
}

pub const WHITE: [&str; 3] = ["smartPage", "whiteEstimated", "whiteReference"];
pub const CROPS: [&str; 5] = ["automatic", "manual", "freehand", "vision", "paperContour"];
const OTHER: [&str; 4] = ["homework", "scan", "autoPaper", "none"];
impl Settings {
    pub fn white(&self) -> bool {
        WHITE.contains(&self.enhancement.as_str())
    }
    pub fn smart(&self) -> bool {
        self.enhancement == "smartPage"
    }
    pub fn requires_paper(&self) -> bool {
        self.white() && !self.smart()
    }
    pub fn crop(&self) -> &str {
        if self.crop_enabled {
            &self.crop_algorithm
        } else {
            "full"
        }
    }
    pub fn book(&self) -> bool {
        self.workflow == Workflow::Book
    }
    pub fn normalize(&mut self) {
        self.seconds = self.seconds.clamp(2, 120);
        self.whitening_strength = self.whitening_strength.clamp(0., 1.);
        self.smart_strength = self.smart_strength.clamp(0., 1.);
        if !CROPS.contains(&self.crop_algorithm.as_str()) {
            self.crop_algorithm = "automatic".into();
        }
        if !self.white() && !OTHER.contains(&self.enhancement.as_str()) {
            self.enhancement = "smartPage".into();
        }
        if !WHITE.contains(&self.last_whitening.as_str()) {
            self.last_whitening = "smartPage".into();
        }
        if self.white() {
            self.last_whitening.clone_from(&self.enhancement);
        }
        if self.requires_paper() {
            self.crop_enabled = true;
        }
        if !["single", "book", "auto", "sheets"].contains(&self.book_layout.as_str()) {
            self.book_layout = "auto".into();
        }
        if !["color", "gray", "bw"].contains(&self.book_color.as_str()) {
            self.book_color = "gray".into();
        }
        if self.orientation != "landscape" {
            self.orientation = "portrait".into();
        }
        for tone in [&mut self.smart_tone, &mut self.whitening_tone] {
            if tone != "strong" {
                *tone = "soft".into();
            }
        }
    }
}

#[derive(Clone, Default, Deserialize, Serialize)]
#[serde(default, rename_all = "camelCase")]
pub struct Status {
    pub organizer: Value,
    pub ready: bool,
    pub busy: bool,
    pub folder: String,
    pub has_selection: bool,
    pub has_reference: bool,
    pub has_flat: bool,
    pub message: String,
    pub phase: String,
    pub removing: bool,
    pub book_folder: bool,
    pub target: String,
    pub selected: usize,
    pub count: usize,
    pub pending: usize,
    pub has_pdf: bool,
    pub book_message: String,
    pub progress: f64,
}
impl Status {
    pub fn occupied(&self) -> bool {
        self.removing
            || matches!(
                self.phase.as_str(),
                "loading" | "scanning" | "draining" | "exporting"
            )
    }
    pub fn editable(&self) -> bool {
        matches!(self.phase.as_str(), "scanning" | "paused")
            && self.selected > 0
            && self.target.is_empty()
            && !self.removing
    }
    pub fn can_export(&self) -> bool {
        matches!(self.phase.as_str(), "scanning" | "paused" | "disconnected")
            && !self.removing
            && (self.count > 0 || self.pending > 0)
            && self.target.is_empty()
    }
}

#[derive(Default)]
pub struct Model {
    pub prefs: Settings,
    pub status: Status,
    pub advanced: bool,
    pub tools_open: bool,
    pub active: bool,
    // Monotonic system uptime in seconds. No catch-up burst after sleep or slow OCR.
    pub deadline: Option<f64>,
    pub remaining: u32,
}
impl Model {
    pub fn locked(&self) -> bool {
        self.active || self.status.busy || self.status.occupied()
    }
    pub fn can_choose(&self) -> bool {
        !self.locked() && !(self.prefs.book() && self.status.book_folder)
    }
    pub fn selection_ready(&self) -> bool {
        self.prefs.crop() != "freehand" || self.status.has_selection
    }
    pub fn can_preview(&self) -> bool {
        !self.prefs.book()
            && !self.locked()
            && self.status.ready
            && self.selection_ready()
            && (self.prefs.enhancement != "whiteReference" || self.status.has_reference)
    }
    pub fn can_primary(&self) -> bool {
        let s = &self.status;
        if self.prefs.book() {
            !s.removing
                && (s.phase == "scanning"
                    || (matches!(s.phase.as_str(), "idle" | "paused")
                        && s.ready
                        && !s.folder.is_empty()))
        } else {
            self.active || (self.can_preview() && !s.folder.is_empty())
        }
    }
    fn schedule(&mut self, now: f64) {
        self.remaining = self.prefs.seconds;
        self.deadline = Some(now + f64::from(self.remaining));
    }
    fn stop(&mut self) {
        self.active = false;
        self.deadline = None;
        self.remaining = 0;
    }
    pub fn dispatch(&mut self, name: &str, v: &Value, now: f64) -> &'static str {
        let choice = v.as_str().unwrap_or("");
        let flag = v.as_bool().unwrap_or(false);
        let s = &self.status;
        match name {
            "sync" => return "",
            "tools" => {
                self.tools_open = !self.tools_open;
                return "";
            }
            "stop" => {
                self.stop();
                return "";
            }
            "finished" if self.active => {
                self.schedule(now);
                return "";
            }
            "tick" if self.active && !s.busy => {
                if let Some(end) = self.deadline {
                    self.remaining = (end - now).ceil().max(0.) as u32;
                    if self.remaining == 0 && s.ready {
                        self.deadline = None;
                        return "capture";
                    }
                }
                return "";
            }
            "primary" if self.can_primary() => match self.prefs.workflow {
                Workflow::Book => {
                    return if s.phase == "scanning" {
                        "pause"
                    } else {
                        "startBook"
                    };
                }
                Workflow::Single => return "capture",
                Workflow::Timed if self.active => {
                    self.stop();
                    return "stopped";
                }
                Workflow::Timed => {
                    self.active = true;
                    self.schedule(now);
                    return "started";
                }
            },
            "openFolder" if !s.folder.is_empty() => return "openFolder",
            "chooseFolder" if self.can_choose() => return "chooseFolder",
            "preview" if self.can_preview() => return "preview",
            "export" if self.prefs.book() && s.can_export() => return "export",
            "openPage" if self.prefs.book() && s.selected > 0 => return "openPage",
            "previous" if self.prefs.book() && s.editable() && s.selected > 1 => return "previous",
            "next" if self.prefs.book() && s.editable() && s.selected < s.count => return "next",
            "rescan" if self.prefs.book() && s.editable() => return "rescan",
            "remove" if self.prefs.book() && s.editable() => return "remove",
            _ if self.locked() => return "",
            "workflow" => {
                self.prefs.workflow = match choice {
                    "single" => Workflow::Single,
                    "timed" => Workflow::Timed,
                    "book" => Workflow::Book,
                    _ => return "",
                };
                return "clearMessage";
            }
            "rotate" => return "rotate",
            "camera" => return "camera",
            _ => {}
        }
        let p = &mut self.prefs;
        if p.book() {
            match name {
                "layout" => p.book_layout = choice.into(),
                "color" => p.book_color = choice.into(),
                "cancelRescan" if s.phase == "paused" => return "cancelRescan",
                "newBook" if matches!(s.phase.as_str(), "paused" | "disconnected") => {
                    return "newBook";
                }
                "openPdf" if s.has_pdf => return "openPdf",
                _ => return "",
            }
        } else {
            match name {
                "seconds" if p.workflow == Workflow::Timed => {
                    p.seconds = v.as_u64().unwrap_or(5).clamp(2, 120) as u32
                }
                "crop" if choice == "full" && !p.requires_paper() => p.crop_enabled = false,
                "crop" if CROPS.contains(&choice) => {
                    p.crop_enabled = true;
                    p.crop_algorithm = choice.into();
                }
                "lock" => p.lock = flag,
                "orientation" => p.orientation = choice.into(),
                "setDefault" => return "setDefault",
                "reset" => return "reset",
                "clear" => return "clear",
                "style" if choice == "white" => p.enhancement = p.last_whitening.clone(),
                "style" if OTHER.contains(&choice) => p.enhancement = choice.into(),
                "style" | "white" if WHITE.contains(&choice) => p.enhancement = choice.into(),
                "tone" if p.smart() => p.smart_tone = choice.into(),
                "tone" => p.whitening_tone = choice.into(),
                "strength" => {
                    let Some(value) = v.as_f64() else { return "" };
                    let strength = (value / 5.).round() / 20.;
                    if p.smart() {
                        p.smart_strength = strength;
                    } else {
                        p.whitening_strength = strength;
                    }
                }
                "advanced" => self.advanced = !self.advanced,
                "flatten" => p.smart_flatten = flag,
                "deskew" => p.text_deskew = flag,
                "flat" if s.has_flat => p.flat_enabled = flag,
                "calibrateFlat" if s.ready && !p.white() => return "calibrateFlat",
                "calibrateWhite"
                    if s.ready
                        && p.enhancement == "whiteReference"
                        && (p.crop() != "freehand" || s.has_selection) =>
                {
                    return "calibrateWhite";
                }
                "pdf" => p.pdf = flag,
                "copy" if p.workflow == Workflow::Single => p.copy_after_capture = flag,
                _ => return "",
            }
        }
        let restored = p.requires_paper() && !p.crop_enabled;
        p.normalize();
        if restored { "restored" } else { "" }
    }
}
