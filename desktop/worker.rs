//! Stdio is private to the child. The UI never has to wait for camera reads,
//! camera reconfiguration, full-resolution JPEG writes, OCR or model loading.
use base64::{Engine, engine::general_purpose::STANDARD};
use scan_assistant::i18n::tr;
use scan_assistant::storage::save_original;
use scan_assistant::trf;
use serde_json::{Value, json};
use std::{
    fs,
    io::{self, BufRead, BufReader, Write},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::mpsc::{self, Receiver, Sender},
    thread,
};

pub struct Worker {
    pub rx: Receiver<Value>,
    tx: Sender<Value>,
    child: Child,
}

pub fn child_command(root: &Path) -> Command {
    let bundled = root.join(if cfg!(windows) {
        "python/python.exe"
    } else {
        "python/bin/python3"
    });
    let exe = std::env::var_os("SCANNER_PYTHON").unwrap_or_else(|| {
        if bundled.exists() {
            bundled.into_os_string()
        } else {
            if cfg!(windows) { "python" } else { "python3" }.into()
        }
    });
    let mut cmd = Command::new(exe);
    cmd.env("SCANNER_LANG", scan_assistant::i18n::language());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000);
    }
    cmd.args(["-B", "-u", "-E", "-s"])
        .arg(root.join("Whitening/desktop_worker.py"));
    cmd
}
fn reserve(event: &Value) -> io::Result<PathBuf> {
    let data = event["data"]
        .as_str()
        .and_then(|bytes| STANDARD.decode(bytes).ok())
        .ok_or(io::ErrorKind::InvalidData)?;
    let dir = Path::new(
        event["folder"]
            .as_str()
            .ok_or(io::ErrorKind::InvalidInput)?,
    );
    let raw = save_original(dir, &data, event["pdf"] == true)?;
    Ok(dir.join(raw.file_name().ok_or(io::ErrorKind::InvalidData)?))
}
impl Worker {
    pub fn start(home: &Path) -> io::Result<Self> {
        let base = std::env::current_exe()?.parent().unwrap().to_owned();
        let root = if base.join("Whitening/desktop_worker.py").is_file() {
            base
        } else {
            std::env::var_os("SCANNER_ROOT")
                .map(PathBuf::from)
                .or_else(|| std::env::var_os("CARGO_MANIFEST_DIR").map(PathBuf::from))
                .unwrap_or(base)
        };
        let mut cmd = child_command(&root);
        if let Ok(log) = fs::File::create(home.join("worker.log")) {
            cmd.stderr(log);
        }
        let mut child = cmd.stdin(Stdio::piped()).stdout(Stdio::piped()).spawn()?;
        let mut input = child.stdin.take().unwrap();
        let output = BufReader::new(child.stdout.take().unwrap());
        let (tx, requests) = mpsc::channel::<Value>();
        let (events, rx) = mpsc::sync_channel(16);
        let ack = tx.clone();
        thread::spawn(move || {
            for request in requests {
                if writeln!(input, "{request}").is_err() {
                    break;
                }
                if request["cmd"] == "quit" {
                    break;
                }
            }
        });
        thread::spawn(move || {
            for line in output.lines().map_while(Result::ok) {
                let Ok(mut event) = serde_json::from_str::<Value>(&line) else {
                    continue;
                };
                if event["type"] == "raw" {
                    match reserve(&event) {
                        Ok(path) => {
                            let _ = ack.send(json!({"cmd":"process","path":path}));
                            continue;
                        }
                        Err(err) => {
                            event = json!({"type":"error","message":trf!("原片保存失败：{0}", err)})
                        }
                    }
                }
                if events.send(event).is_err() {
                    break;
                }
            }
            let _=events.send(json!({"type":"exited","message":tr("本地处理组件已退出，请检查 worker.log 并重新启动")}));
        });
        Ok(Self { tx, rx, child })
    }
    pub fn send(&self, value: Value) {
        let _ = self.tx.send(value);
    }
}
impl Drop for Worker {
    fn drop(&mut self) {
        self.send(json!({"cmd":"quit"}));
        for _ in 0..20 {
            if matches!(self.child.try_wait(), Ok(Some(_))) {
                return;
            }
            thread::sleep(std::time::Duration::from_millis(20));
        }
        // The child also handles EOF, draining any queued scans before exit.
    }
}
