//! One background job per window. Only UI-selected directories or captured
//! paths can enter a job. The UI and MCP see a summary, never raw OCR lines.
use crate::i18n::tr;
use serde_json::{Value, json};
use std::{
    fs,
    io::{self, BufRead, BufReader, Write},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::mpsc,
    thread,
};

pub fn tasks() -> [(&'static str, &'static str); 8] {
    [
        ("audit", tr("页码与质量检查")),
        ("archive", tr("试卷自动归档")),
        ("book", tr("分章 PDF 与书签")),
        ("mistakes", tr("按知识点收集错题")),
        ("tune", tr("自动选择净白参数")),
        ("structure", tr("Word、Excel 与 LaTeX")),
        ("formula", tr("单独公式转 LaTeX")),
        ("all", tr("全部整理")),
    ]
}

fn existing(folder: &Path) -> io::Result<Vec<PathBuf>> {
    let order = folder.join("页序.json");
    let mut list = vec![];
    if order.is_file() && !order.is_symlink() {
        let entries: Vec<Value> = serde_json::from_slice(&fs::read(order)?)?;
        for entry in entries {
            let name = entry["page"].as_str().ok_or(io::ErrorKind::InvalidData)?;
            if Path::new(name).file_name() != Some(name.as_ref()) {
                return Err(io::ErrorKind::InvalidData.into());
            }
            let p = folder.join(name);
            if !p.is_file() || p.is_symlink() {
                return Err(io::ErrorKind::InvalidData.into());
            }
            list.push(p);
        }
    } else {
        for entry in fs::read_dir(folder)? {
            let entry = entry?;
            let p = entry.path();
            if entry.file_type()?.is_file()
                && !entry.file_name().to_string_lossy().starts_with('.')
                && p.extension().and_then(|s| s.to_str()).is_some_and(|s| {
                    matches!(s.to_ascii_lowercase().as_str(), "jpg" | "jpeg" | "png")
                })
            {
                list.push(p)
            }
        }
        list.sort_by_cached_key(|p| {
            let n = p
                .file_stem()
                .and_then(|v| v.to_str())
                .and_then(|v| v.parse::<u64>().ok())
                .unwrap_or(u64::MAX);
            (n, p.clone())
        });
    }
    if list.is_empty() {
        return Err(io::Error::other(tr("没有扫描图片")));
    }
    Ok(list)
}
fn command() -> io::Result<Command> {
    let exe = std::env::current_exe()?;
    let dir = exe.parent().ok_or(io::ErrorKind::NotFound)?;
    #[cfg(target_os = "macos")]
    if dir.ends_with("Contents/MacOS") {
        let mut c = Command::new(dir.join("../Resources/WhiteningRuntime/whiten-helper"));
        c.env("SCANNER_LANG", crate::i18n::language());
        c.arg("--organize");
        return Ok(c);
    }
    let root = if dir.join("Whitening/organizer.py").is_file() {
        dir.to_owned()
    } else {
        std::env::var_os("SCANNER_ROOT")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")))
    };
    let bundled = root.join(if cfg!(windows) {
        "python/python.exe"
    } else {
        "python/bin/python3"
    });
    let py = std::env::var_os("SCANNER_PYTHON").unwrap_or_else(|| {
        if bundled.exists() {
            bundled.into()
        } else if cfg!(windows) {
            "python".into()
        } else {
            "python3".into()
        }
    });
    let mut c = Command::new(py);
    c.env("SCANNER_LANG", crate::i18n::language());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        c.creation_flags(0x08000000);
    }
    c.args(["-B", "-u", "-E", "-s"])
        .arg(root.join("Whitening/organizer.py"));
    Ok(c)
}

struct Worker {
    child: Child,
    rx: mpsc::Receiver<Value>,
    quick: bool,
}
impl Drop for Worker {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
impl Worker {
    fn start(job: Value) -> io::Result<Self> {
        let mut child = command()?
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()?;
        let mut input = child.stdin.take().unwrap();
        let output = BufReader::new(child.stdout.take().unwrap());
        let (tx, rx) = mpsc::channel();
        let quick = job["task"] == "quick";
        thread::spawn(move || {
            let _ = write!(input, "{job}");
            drop(input);
            for line in output.lines().map_while(Result::ok) {
                if let Ok(data) = serde_json::from_str::<Value>(&line)
                    && tx.send(data).is_err()
                {
                    break;
                }
            }
        });
        Ok(Self { child, rx, quick })
    }
}
pub struct Organizer {
    singles: Vec<PathBuf>,
    external: Vec<PathBuf>,
    task: String,
    worker: Option<Worker>,
    auto: bool,
    queued: std::collections::VecDeque<PathBuf>,
    pub report: Option<PathBuf>,
    summary: Value,
    note: String,
    quality: String,
    retake: bool,
}
impl Default for Organizer {
    fn default() -> Self {
        Self {
            singles: vec![],
            external: vec![],
            task: "audit".into(),
            worker: None,
            auto: true,
            queued: Default::default(),
            report: None,
            summary: Value::Null,
            note: String::new(),
            quality: String::new(),
            retake: false,
        }
    }
}
impl Organizer {
    fn running(&self) -> bool {
        self.worker.as_ref().is_some_and(|w| !w.quick)
    }
    pub fn status(&self) -> Value {
        json!({"task":self.task,"auto":self.auto,"singles":self.singles.len(),"external":self.external.len(),"running":self.running(),"hasReport":self.report.is_some(),"summary":self.summary,"note":self.note,"quality":self.quality,"retake":self.retake})
    }
    pub fn event(&mut self, key: &str, value: &Value) -> bool {
        match key {
            "poll" => return self.poll(),
            "saved" | "pageSaved" => {
                let Some(path) = value.as_str().map(PathBuf::from) else {
                    return false;
                };
                if key == "saved" {
                    if self
                        .singles
                        .last()
                        .is_some_and(|last| last.parent() != path.parent())
                    {
                        self.singles.clear()
                    }
                    self.singles.push(path.clone());
                }
                if self.auto {
                    self.queued.push_back(path)
                }
            }
            "organizeFolder" if !self.running() => {
                self.external.clear();
                self.report = None;
                self.summary = Value::Null;
                match value.as_str().map(Path::new).map(existing) {
                    Some(Ok(paths)) => {
                        self.external = paths;
                        self.note = tr("已选择已有扫描").into()
                    }
                    Some(Err(_)) => self.note = tr("未读到图片，请核对目录和页序").into(),
                    None => self.note.clear(),
                }
            }
            "organizeTask" if !self.running() => {
                if let Some(t) = value.as_str()
                    && tasks().iter().any(|(k, _)| *k == t)
                {
                    self.task = t.to_owned()
                }
            }
            "organizeAuto" => {
                self.auto = value == true;
                if !self.auto {
                    self.queued.clear();
                    self.quality.clear();
                    self.retake = false;
                    if !self.running() {
                        self.worker = None
                    }
                }
            }
            "organize" if !self.running() => {
                let t = value["task"].as_str().unwrap_or(&self.task).to_owned();
                if !tasks().iter().any(|(k, _)| *k == t) {
                    return false;
                }
                self.task = t;
                let mut files: Vec<PathBuf> = if !self.external.is_empty() {
                    self.external.clone()
                } else if value["book"] == true {
                    serde_json::from_value(value["files"].clone()).unwrap_or_default()
                } else {
                    self.singles.clone()
                };
                if files.is_empty() {
                    self.note = tr("请先拍摄或选择已有扫描").into();
                    return true;
                }
                if self.task == "tune" {
                    files = vec![files.pop().unwrap()]
                }
                self.worker = None;
                self.queued.clear();
                self.note = tr("正在准备本地识别…").into();
                self.report = None;
                self.summary = Value::Null;
                let job = json!({"files":files,"task":self.task,"question":value["question"],"page":value["page"]});
                match Worker::start(job) {
                    Ok(w) => self.worker = Some(w),
                    Err(_) => self.note = tr("无法启动整理组件").into(),
                }
            }
            _ => return false,
        }
        true
    }
    fn poll(&mut self) -> bool {
        if self.worker.is_none()
            && let Some(path) = self.queued.pop_front()
        {
            self.worker = Worker::start(json!({"task":"quick","files":[path]})).ok();
        }
        let Some(w) = self.worker.as_ref() else {
            return false;
        };
        let mut v = match w.rx.try_recv() {
            Ok(v) => v,
            Err(mpsc::TryRecvError::Empty) => return false,
            Err(_) => json!({"error":tr("整理组件已退出，请重试")}),
        };
        if let Some(p) = v["progress"].as_str() {
            self.note = p.into();
            return true;
        }
        if w.quick {
            self.retake = v["done"]["retake"] == true;
            self.quality = v["done"]["message"]
                .as_str()
                .unwrap_or(tr("质检未完成"))
                .to_owned();
        } else if let Some(err) = v["error"].as_str() {
            self.note = err.into();
        } else if let Some(obj) = v["done"].as_object_mut() {
            self.report = obj
                .remove("report")
                .and_then(|f| f.as_str().map(PathBuf::from));
            self.summary = v["done"].take();
            self.note = self.summary["message"]
                .as_str()
                .unwrap_or(tr("整理完成"))
                .to_owned();
        } else {
            return false;
        }
        self.worker = None;
        true
    }
}

pub fn available(info: &Value, book: bool, count: usize) -> usize {
    let ext = info["external"].as_u64().unwrap_or(0) as usize;
    if ext > 0 {
        ext
    } else if book {
        count
    } else {
        info["singles"].as_u64().unwrap_or(0) as usize
    }
}
