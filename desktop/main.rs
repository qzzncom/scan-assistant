//! Standalone NSH desktop app. No AppKit view factories or Swift linkage.
#![cfg_attr(target_os = "windows", windows_subsystem = "windows")]
mod controller;
mod worker;
use controller::{Controller, Page};
use nsh_base::button;
use nsh_core::{
    Bounds, Points, ResizeMode,
    element::{
        Stored, TouchEvent, desktop::window, open_url, pick_paths, set_interval, spawn, stored,
    },
    file_dialog::OpenDialog,
    prelude::*,
};
#[cfg(target_os = "linux")]
use nsh_platform_linux as platform;
#[cfg(target_os = "macos")]
use nsh_platform_macos as platform;
#[cfg(target_os = "windows")]
use nsh_platform_windows as platform;
use scan_assistant::i18n::{self, tr};
use scan_assistant::screen::{Row, Screen, Section};
use scan_assistant::trf;
use serde_json::{Value, json};
use std::time::Duration;

fn main() -> impl std::process::Termination {
    platform::run_app(
        platform::AppSource::Rust(platform::Root::of::<Scanner>()),
        platform::AppOptions {
            title: tr("高拍扫描助手").into(),
            size: (1140, 780),
            #[cfg(not(target_os = "macos"))]
            app_id: "local.leisheng.scanassistant".into(),
            ..Default::default()
        },
    )
}
#[component]
fn Scanner() -> impl IntoElement {
    let language = signal(i18n::preference());
    window()
        .id("main")
        .title(move || {
            language.get();
            tr("高拍扫描助手").to_owned()
        })
        .default_size(nsh_core::Size {
            width: Points(1140.),
            height: Points(780.),
        })
        .restore_bounds(true)
        .content(move || workspace(language))
}
#[derive(Clone, Copy)]
struct Ui {
    state: Stored<Controller>,
    language: Signal<&'static str>,
    about: Signal<bool>,
    screen: Signal<Screen>,
    img: Signal<String>,
    pages: Signal<Vec<Page>>,
    selected: Signal<usize>,
    camera: Signal<bool>,
    mcp_panel: Signal<bool>,
    control: Signal<bool>,
    images: Signal<bool>,
    label: Signal<String>,
    mode: Signal<String>,
    locked: Signal<bool>,
    popup: Signal<String>,
    confirm: Signal<bool>,
}
impl Ui {
    fn sync(self) {
        self.state.with(|c| {
            if self.language.get_untracked() != i18n::preference() {
                self.language.set(i18n::preference());
            }
            self.screen.set(c.screen());
            self.pages.set(if c.model.prefs.book() {
                c.pages.clone()
            } else {
                vec![]
            });
            self.selected.set(c.model.status.selected);
            self.mode.set(
                json!(c.model.prefs.workflow)
                    .as_str()
                    .unwrap_or_default()
                    .to_string(),
            );
            self.locked.set(c.model.locked());
            self.camera.set(c.camera_panel);
            self.control.set(c.agent.is_some());
            self.images.set(c.allow_images);
            self.confirm.set(c.confirm_new);
            let src = c
                .source
                .as_u64()
                .map(|n| trf!("摄像头 {0}", n + 1))
                .unwrap_or_else(|| tr("本地图片").into());
            self.label.set(if c.model.status.ready {
                format!("{}  ·  {} × {}", src, c.size[0], c.size[1])
            } else {
                src
            });
        })
    }
    fn action(self, key: &str, value: Value) {
        self.popup.set(String::new());
        if matches!(key, "chooseFolder" | "pick" | "organizePick") {
            let folder = key != "pick";
            let organize = key == "organizePick";
            spawn(async move {
                let request = if folder {
                    OpenDialog::folders()
                } else {
                    OpenDialog::files()
                };
                match pick_paths(request).await {
                    Ok(Some(paths)) => {
                        if let Some(p) = paths.into_iter().next() {
                            self.state.with(|c| {
                                if organize {
                                    c.action("organizeFolder", json!(p))
                                } else {
                                    c.choose(folder, p)
                                }
                            });
                        }
                    }
                    Err(err) => self.state.with(|c| c.model.status.message = err),
                    _ => {}
                }
                self.sync();
            });
        } else {
            self.state.with(|c| c.action(key, value));
            self.sync();
        }
    }
    fn update(self) {
        let changed = self.state.with(|c| {
            let changed = c.poll();
            let pic = c.proof.as_ref().unwrap_or(&c.live);
            if !self.img.with_untracked(|s| s == pic) {
                self.img.set(pic.clone());
            }
            changed
        });
        if changed {
            self.sync();
        }
    }
}
fn fg() -> Hsla {
    if dark() { rgb(0xeeeef3) } else { rgb(0x202127) }.into()
}
fn bg() -> Hsla {
    if dark() { rgb(0x1c1d22) } else { rgb(0xeff1f5) }.into()
}
fn panel() -> Hsla {
    if dark() { rgb(0x292b31) } else { rgb(0xffffff) }.into()
}
fn soft() -> Hsla {
    if dark() { rgb(0x393c44) } else { rgb(0xe6eaf1) }.into()
}
fn accent() -> Hsla {
    rgb(0x1264d5).into()
}
fn key(
    title: impl Fn() -> String + 'static,
    active: impl Fn() -> bool + Copy + 'static,
    disabled: impl Fn() -> bool + 'static,
    click: impl Fn() + 'static,
) -> impl IntoElement {
    button()
        .h(px(32.))
        .px(px(9.))
        .rounded(px(7.))
        .items_center()
        .justify_center()
        .bg(move || if active() { accent() } else { soft() })
        .disabled(disabled)
        .disabled_style(|s| s.opacity(0.46))
        .hover(|s| s.opacity(0.85))
        .active(|s| s.opacity(0.6))
        .on_press(click)
        .child(
            text(title)
                .font_weight(FontWeight::MEDIUM)
                .text_size(px(13.))
                .number_of_lines(1)
                .text_color(move || if active() { rgb(0xffffff).into() } else { fg() }),
        )
}
fn plain(ui: Ui, label: &'static str, id: &'static str) -> impl IntoElement {
    key(
        move || label.into(),
        || false,
        move || ui.locked.get(),
        move || ui.action(id, Value::Null),
    )
}
fn render_control(ui: Ui, spec: ReadSignal<Value>) -> AnyElement {
    let init = spec.get_untracked();
    let id = init["id"].as_str().unwrap_or("").to_owned();
    let kind = init["kind"].as_str().unwrap_or("");
    let disabled = move || spec.with(|s| s["enabled"] != true);
    let title = move || spec.with(|s| s["title"].as_str().unwrap_or_default().to_string());
    let click =
        move |v: Value| spec.with_untracked(|s| ui.action(s["id"].as_str().unwrap_or_default(), v));
    match kind {
        "segments" => view()
            .flex_row()
            .gap(px(4.))
            .flex_1()
            .child(each(
                move || spec.get()["items"].as_array().cloned().unwrap_or_default(),
                |v: &Value| v[0].to_string(),
                move |item, _| {
                    view().flex_1().child(key(
                        move || item.get()[1].as_str().unwrap_or_default().to_string(),
                        move || spec.get()["value"] == item.get()[0],
                        disabled,
                        move || click(item.get_untracked()[0].clone()),
                    ))
                },
            ))
            .into_element(),
        "choice" => {
            let toggle = id.clone();
            view()
                .flex_1()
                .child(key(
                    move || {
                        let c = spec.get();
                        let value = c["items"]
                            .as_array()
                            .and_then(|a| a.iter().find(|p| p[0] == c["value"]))
                            .and_then(|p| p[1].as_str())
                            .unwrap_or_default();
                        format!("{value}  ▾")
                    },
                    || false,
                    disabled,
                    move || {
                        ui.popup.set(if ui.popup.get_untracked() == toggle {
                            String::new()
                        } else {
                            toggle.clone()
                        })
                    },
                ))
                .child(when(
                    move || ui.popup.get() == id,
                    move || {
                        view().gap(px(3.)).pt(px(4.)).child(each(
                            move || spec.get()["items"].as_array().cloned().unwrap_or_default(),
                            |v: &Value| v[0].to_string(),
                            move |item, _| {
                                key(
                                    move || item.get()[1].as_str().unwrap_or_default().to_string(),
                                    move || spec.get()["value"] == item.get()[0],
                                    disabled,
                                    move || click(item.get_untracked()[0].clone()),
                                )
                            },
                        ))
                    },
                ))
                .into_element()
        }
        "slider" | "stepper" => {
            let slider = kind == "slider";
            let delta = if slider { 5 } else { 1 };
            let adjust = move |n: i64| {
                click(json!(
                    (spec.get_untracked()["value"].as_f64().unwrap_or_default() as i64 + n)
                        .clamp(if slider { 0 } else { 2 }, if slider { 100 } else { 120 })
                ))
            };
            view()
                .flex_1()
                .flex_row()
                .items_center()
                .justify_between()
                .child(key(
                    || " − ".into(),
                    || false,
                    disabled,
                    move || adjust(-delta),
                ))
                .child(
                    text(move || {
                        format!(
                            "{:.0}{}",
                            spec.get()["value"].as_f64().unwrap_or_default(),
                            if slider { "%" } else { tr(" 秒") }
                        )
                    })
                    .text_color(fg)
                    .text_size(px(13.))
                    .tabular_nums(),
                )
                .child(key(
                    || " + ".into(),
                    || false,
                    disabled,
                    move || adjust(delta),
                ))
                .into_element()
        }
        "toggle" => key(
            move || {
                if spec.get()["value"] == true {
                    tr(" 已开 ").into()
                } else {
                    tr(" 已关 ").into()
                }
            },
            move || spec.get()["value"] == true,
            disabled,
            move || click(json!(spec.get_untracked()["value"] != true)),
        )
        .into_element(),
        "disclosure" => view()
            .flex_1()
            .child(key(
                move || {
                    if id == "tools" {
                        let arrow = if spec.get()["value"] == true {
                            "▴"
                        } else {
                            "▾"
                        };
                        format!("{}  {arrow}", title())
                    } else if spec.get()["value"] == true {
                        tr("收起高级选项").into()
                    } else {
                        tr("高级选项  ▾").into()
                    }
                },
                || false,
                disabled,
                move || click(Value::Null),
            ))
            .into_element(),
        _ => {
            let main = kind == "primary";
            view()
                .flex_1()
                .child(key(
                    title,
                    move || main,
                    disabled,
                    move || click(Value::Null),
                ))
                .into_element()
        }
    }
}
fn row(ui: Ui, r: ReadSignal<Row>) -> impl IntoElement {
    let initial = r.get_untracked();
    view()
        .flex_row()
        .gap(px(5.))
        .items_center()
        .flex_shrink_0()
        .when(!initial.title.is_empty(), |v| {
            v.child(
                text(move || r.get().title)
                    .text_size(px(13.))
                    .text_color(fg)
                    .when(initial.controls[0]["kind"] == "toggle", |v| v.flex_1())
                    .when(initial.controls[0]["kind"] != "toggle", |v| {
                        v.w(px(if scan_assistant::i18n::wide_labels() {
                            112.
                        } else {
                            85.
                        }))
                    }),
            )
        })
        .child(each(
            move || r.get().controls,
            |c: &Value| c["id"].to_string(),
            move |c, _| render_control(ui, c),
        ))
}
fn section(ui: Ui, g: ReadSignal<Section>) -> impl IntoElement {
    view()
        .flex_shrink_0()
        .gap(px(8.))
        .child(
            text(move || g.get().title)
                .text_color(fg)
                .font_weight(FontWeight::SEMIBOLD)
                .text_size(px(14.)),
        )
        .child(
            view()
                .bg(panel)
                .rounded(px(12.))
                .p(px(12.))
                .gap(px(8.))
                .child(each(
                    move || g.get().rows,
                    |r: &Row| r.key.clone(),
                    move |r, _| row(ui, r),
                )),
        )
        .child(when(
            move || !g.get().hint.is_empty(),
            move || text(move || g.get().hint).text_color(fg).text_size(px(12.)),
        ))
}
fn camera(ui: Ui) -> impl IntoElement {
    let choice = signal(json!({
        "kind":"choice", "id":"language", "enabled":true,
        "value":i18n::preference(), "items":i18n::options()
    }));
    let mut v = view()
        .gap(px(7.))
        .flex_shrink_0()
        .child(text(tr("界面语言")).text_size(px(13.)).text_color(fg))
        .child(render_control(ui, choice.read_only()))
        .child(key(
            || tr("关于").into(),
            move || ui.about.get(),
            || false,
            move || {
                ui.about.set(!ui.about.get_untracked());
            },
        ))
        .child(when(
            move || ui.about.get(),
            move || {
                view()
                    .gap(px(5.))
                    .p(px(10.))
                    .bg(panel)
                    .rounded(px(8.))
                    .child(
                        text(tr("高拍扫描助手"))
                            .text_color(fg)
                            .font_weight(FontWeight::SEMIBOLD),
                    )
                    .child(
                        text(trf!("版本 {0}", env!("CARGO_PKG_VERSION")))
                            .text_size(px(12.))
                            .text_color(fg),
                    )
                    .child(text(tr("开发者网站")).text_size(px(12.)).text_color(fg))
                    .child(key(
                        || scan_assistant::DEVELOPER_WEBSITE.into(),
                        || false,
                        || false,
                        || {
                            drop(open_url(scan_assistant::DEVELOPER_WEBSITE));
                        },
                    ))
            },
        ))
        .child(
            text(tr("摄像头设置"))
                .text_size(px(14.))
                .text_color(fg)
                .font_weight(FontWeight::SEMIBOLD),
        );
    let mut devices = view().flex_row().gap(px(5.));
    for n in 0..6 {
        devices = devices.child(view().flex_1().child(key(
            move || format!("{}", n + 1),
            || false,
            move || ui.locked.get(),
            move || ui.action("source", json!(n)),
        )));
    }
    v = v.child(devices);
    for (label, code, step) in [
        (tr("自动对焦"), "AUTOFOCUS", 1),
        (tr("亮度"), "BRIGHTNESS", 1),
        (tr("对比度"), "CONTRAST", 1),
        (tr("锐度"), "SHARPNESS", 1),
        (tr("自动白平衡"), "AUTO_WB", 1),
        (tr("白平衡"), "WB_TEMPERATURE", 100),
    ] {
        let auto = code.starts_with("AUTO");
        let control = move |value: Value| {
            ui.action(
                "control",
                json!({"cmd":"control","key":code,"label":label,"value":value,"step":step}),
            )
        };
        v = v.child(
            view()
                .flex_row()
                .gap(px(6.))
                .items_center()
                .child(text(label).flex_1().text_size(px(13.)).text_color(fg))
                .child(key(
                    move || if auto { tr("停用") } else { " − " }.into(),
                    || false,
                    move || ui.locked.get(),
                    move || control(if auto { json!(0) } else { json!("-") }),
                ))
                .child(key(
                    move || if auto { tr("开启") } else { " + " }.into(),
                    || false,
                    move || ui.locked.get(),
                    move || control(if auto { json!(1) } else { json!("+") }),
                )),
        );
    }
    v
}
fn workspace(language: Signal<&'static str>) -> impl IntoElement {
    let ui = Ui {
        language,
        about: signal(false),
        state: stored(Controller::new(
            scan_assistant::settings_home()
                .unwrap_or_else(|| std::env::temp_dir().join(".document-camera-scanner")),
        )),
        screen: signal(Screen::default()),
        img: signal(String::new()),
        pages: signal(vec![]),
        selected: signal(0),
        camera: signal(false),
        mcp_panel: signal(false),
        control: signal(false),
        images: signal(false),
        label: signal(String::new()),
        mode: signal(String::new()),
        locked: signal(false),
        popup: signal(String::new()),
        confirm: signal(false),
    };
    let revoke = move || {
        ui.state.with(|c| {
            c.agent = None;
            c.allow_images = false;
        });
        ui.control.set(false);
        ui.images.set(false);
    };
    nsh_core::element::desktop::current_window().on_close_press(move |_| revoke());
    nsh_core::element::desktop::on_last_window_closed(revoke);
    ui.sync();
    set_interval(Duration::from_millis(45), move || ui.update());
    dynamic(move || {
        ui.language.get();
        // Recreate localized controls while retaining the camera and scan session.
        layout(ui)
    })
}

fn layout(ui: Ui) -> impl IntoElement {
    let mut toolbar = view()
        .flex_row()
        .gap(px(6.))
        .p(px(12.))
        .items_center()
        .flex_shrink_0()
        .bg(panel);
    for (mode, label) in [
        ("single", tr("单拍")),
        ("timed", tr("定时连拍")),
        ("book", tr("智能连扫")),
    ] {
        toolbar = toolbar.child(key(
            move || label.into(),
            move || ui.mode.get() == mode,
            move || ui.locked.get(),
            move || ui.action("workflow", json!(mode)),
        ));
    }
    toolbar = toolbar
        .child(
            text(move || ui.label.get())
                .text_size(px(12.))
                .text_color(fg)
                .flex_1()
                .pl(px(10.))
                .number_of_lines(1),
        )
        .child(key(
            move || {
                if ui.images.get() {
                    tr("MCP · 看图")
                } else if ui.control.get() {
                    tr("MCP · 已开")
                } else {
                    "MCP"
                }
                .into()
            },
            move || ui.control.get(),
            || false,
            move || ui.mcp_panel.set(!ui.mcp_panel.get_untracked()),
        ))
        .child(plain(ui, tr("打开图片"), "pick"))
        .child(plain(ui, tr("旋转"), "rotate"))
        .child(plain(ui, tr("设置"), "cameraPanel"));
    let preview = view()
        .flex_1()
        .bg(rgb(0x16181c))
        .rounded(px(12.))
        .overflow_hidden()
        .items_center()
        .justify_center()
        .on_layout(move |b: &Bounds<Points>| {
            ui.state
                .with(|c| c.preview = [b.size.width.0 as f64, b.size.height.0 as f64])
        })
        .on_touch(move |t: &TouchEvent| {
            if let Some(pt) = t.points.first() {
                ui.state
                    .with(|c| c.touch(t.phase, pt.location.x.0 as f64, pt.location.y.0 as f64));
                if matches!(
                    t.phase,
                    nsh_core::TouchPhase::End | nsh_core::TouchPhase::Cancel
                ) {
                    ui.sync();
                }
            }
        })
        .child(
            when(
                move || !ui.img.get().is_empty(),
                move || {
                    image(move || ui.img.get())
                        .size_full()
                        .object_fit(ResizeMode::Contain)
                        .pointer_events(PointerEvents::None)
                },
            )
            .otherwise(move || {
                text(tr("连接高拍仪，或打开本地图片"))
                    .text_color(rgb(0xe4e5e8))
                    .text_size(px(16.))
            }),
        );
    let shelf = when(
        move || !ui.pages.with(Vec::is_empty),
        move || {
            scroll()
                .horizontal()
                .h(px(98.))
                .child(view().flex_row().gap(px(6.)).child(each(
                    move || ui.pages.get(),
                    |p: &Page| p.id.clone(),
                    move |page, i| {
                        button()
                            .on_press(move || ui.action("page", json!(i.get_untracked() + 1)))
                            .rounded(px(6.))
                            .p(px(4.))
                            .bg(move || {
                                if ui.selected.get() == i.get() + 1 {
                                    accent()
                                } else {
                                    soft()
                                }
                            })
                            .child(
                                image(move || page.get().thumb)
                                    .w(px(60.))
                                    .h(px(66.))
                                    .object_fit(ResizeMode::Contain),
                            )
                            .child(
                                text(move || trf!("第 {0} 页", i.get() + 1))
                                    .text_size(px(12.))
                                    .text_color(move || {
                                        if ui.selected.get() == i.get() + 1 {
                                            rgb(0xffffff).into()
                                        } else {
                                            fg()
                                        }
                                    }),
                            )
                    },
                )))
        },
    );
    let side = view()
        .w(px(if scan_assistant::i18n::wide_labels() {400.} else {342.}))
        .flex_shrink_0()
        .child(
            scroll().flex_1().child(
                view()
                    .p(px(14.))
                    .flex_shrink_0()
                    .gap(px(14.))
                    .child(when(move||ui.mcp_panel.get(), move||{
                        view().gap(px(8.)).flex_shrink_0()
                            .child(key(move||if ui.control.get(){tr("关闭本机 MCP 控制")}else{tr("允许本机 MCP 控制扫描")}.into(),move||ui.control.get(),||false,move||ui.action("mcpControl",Value::Null)))
                            .child(text(tr("本机同一用户的智能体可拍摄、修改设置、检查成片和导出 PDF。退出后权限失效。")).text_size(px(12.)).text_color(fg))
                            .child(key(move||if ui.images.get(){tr("关闭成片缩略图共享")}else{tr("允许查看成片缩略图")}.into(),move||ui.images.get(),move||!ui.control.get(),move||ui.action("mcpImages",Value::Null)))
                            .child(text(tr("默认仅返回指标。开启看图后，请求的成片缩略图可能随对话发送给模型服务商。")).text_size(px(12.)).text_color(fg))
                    }))
                    .child(when(move || ui.camera.get(), move || camera(ui)))
                    .child(each(
                        move || ui.screen.get().sections,
                        |s: &Section| s.title.clone(),
                        move |g, _| section(ui, g),
                    )),
            ),
        )
        .child(
            view()
                .flex_shrink_0()
                .bg(panel)
                .p(px(14.))
                .gap(px(8.))
                .child(when(
                    move || !ui.screen.get().note.is_empty(),
                    move || {
                        text(move || ui.screen.get().note)
                            .number_of_lines(4)
                            .text_color(fg)
                            .text_size(px(13.))
                    },
                ))
                .child(when(
                    move || ui.confirm.get(),
                    move || plain(ui, tr("取消新建"), "cancelNew"),
                ))
                .child(each(
                    move || ui.screen.get().buttons,
                    |r: &Row| r.key.clone(),
                    move |r, _| row(ui, r),
                )),
        );
    view().flex_1().bg(bg).child(toolbar).child(
        view()
            .flex_1()
            .flex_row()
            .child(
                view()
                    .flex_1()
                    .p(px(12.))
                    .gap(px(8.))
                    .child(preview)
                    .child(shelf),
            )
            .child(side),
    )
}

#[cfg(test)]
mod tests;
