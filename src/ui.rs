//! NSH owns the whole content area. AppKit supplies individual form
//! controls and the AVFoundation preview, never an entire settings panel.
use crate::screen::{Row, Screen, Section};
use nsh_core::{
    element::{dark, native, on_host_event},
    prelude::*,
};
use nsh_platform_macos::{
    AppOptions, AppView, NativeComponent, Root,
    objc2::{MainThreadMarker, rc::Retained},
    objc2_app_kit::NSView,
};
use serde_json::Value;
use std::{
    ffi::{CString, c_char},
    rc::Rc,
};

unsafe extern "C" {
    fn scanner_make_native(preview: bool) -> *mut NSView;
    fn scanner_apply_native(view: *const NSView, props: *const c_char);
}

struct Control(Retained<NSView>);
impl NativeComponent for Control {
    fn view(&self) -> Retained<NSView> {
        self.0.clone()
    }
    fn set_prop(&mut self, key: &str, value: Option<&Value>) {
        if key == "spec"
            && let Some(spec) = value
            && let Ok(c) = CString::new(spec.to_string())
        {
            // SAFETY: AppKit mounts on main. Both borrows last through this synchronous call.
            unsafe {
                scanner_apply_native(Retained::as_ptr(&self.0), c.as_ptr());
            }
        }
    }
}

fn foreground() -> Hsla {
    if dark() {
        rgb(0xf1f1f3).into()
    } else {
        rgb(0x222226).into()
    }
}
fn secondary() -> Hsla {
    if dark() {
        rgb(0xbcbcc2).into()
    } else {
        rgb(0x56565e).into()
    }
}
fn panel() -> Hsla {
    if dark() {
        rgb(0x202023).into()
    } else {
        rgb(0xf5f5f7).into()
    }
}
fn line() -> Hsla {
    if dark() {
        rgb(0x3b3b40).into()
    } else {
        rgb(0xdddddf).into()
    }
}

fn render_row(row: ReadSignal<Row>, _: ReadSignal<usize>) -> impl IntoElement {
    let initial = row.get_untracked();
    let title = !initial.title.is_empty();
    view()
        .flex_row()
        .items_center()
        .gap(px(5.))
        .h(px(initial.height as f32))
        .flex_shrink_0()
        .when(title, |v| {
            v.child(
                text(move || row.get().title)
                    .text_size(px(13.))
                    .text_color(foreground)
                    .w(if initial.controls[0]["kind"] == "toggle" {
                        px(if crate::i18n::wide_labels() {
                            262.
                        } else {
                            204.
                        })
                    } else {
                        px(if crate::i18n::wide_labels() {
                            112.
                        } else {
                            86.
                        })
                    }),
            )
        })
        .child(each(
            move || row.get().controls,
            |spec: &Value| spec["id"].as_str().unwrap_or_default().to_owned(),
            |spec, _| {
                let init = spec.get_untracked();
                let width = init["width"].as_f64();
                native("ScannerControl")
                    .test_id(init["id"].as_str().unwrap_or_default())
                    .h(px(32.))
                    .when_some(width, |v, w| v.w(px(w as f32)))
                    .when(width.is_none(), |v| v.flex_1())
                    .prop("spec", move || spec.get())
            },
        ))
}
fn section(group: ReadSignal<Section>, _: ReadSignal<usize>) -> impl IntoElement {
    view()
        .gap(px(7.))
        .flex_shrink_0()
        .child(
            text(move || group.get().title)
                .text_size(px(13.))
                .font_weight(FontWeight::SEMIBOLD)
                .text_color(foreground),
        )
        .child(
            view()
                .rounded(px(12.))
                .bg(|| if dark() { rgb(0x2d2d31) } else { rgb(0xffffff) })
                .px(px(12.))
                .py(px(7.))
                .gap(px(4.))
                .flex_shrink_0()
                .child(each(
                    move || group.get().rows,
                    |r: &Row| r.key.clone(),
                    render_row,
                )),
        )
        .child(when(
            move || !group.get().hint.is_empty(),
            move || {
                text(move || group.get().hint)
                    .text_size(px(12.))
                    .text_color(secondary)
            },
        ))
}
#[component]
fn Workspace() -> impl IntoElement {
    let screen = signal(Screen::default());
    on_host_event("screen", move |value| {
        if let Ok(next) = serde_json::from_value(value.clone()) {
            screen.set(next);
        }
    });
    view()
        .size_full()
        .flex_row()
        .bg(panel)
        .child(
            view()
                .flex_1()
                .p(px(12.))
                .child(native("Viewfinder").test_id("viewfinder").flex_1()),
        )
        .child(view().w(px(1.)).bg(line))
        .child(
            view()
                .w(move || {
                    screen.with(|_| {
                        px(if crate::i18n::wide_labels() {
                            396.
                        } else {
                            338.
                        })
                    })
                })
                .flex_shrink_0()
                .child(scroll().flex_1().child(
                    view().p(px(18.)).gap(px(19.)).flex_shrink_0().child(each(
                        move || screen.get().sections,
                        |s: &Section| s.title.clone(),
                        section,
                    )),
                ))
                .child(view().h(px(1.)).bg(line))
                .child(
                    view()
                        .p(px(15.))
                        .gap(px(7.))
                        .flex_shrink_0()
                        .child(when(
                            move || !screen.get().note.is_empty(),
                            move || {
                                text(move || screen.get().note)
                                    .text_size(px(12.))
                                    .text_color(secondary)
                            },
                        ))
                        .child(each(
                            move || screen.get().buttons,
                            |r: &Row| r.key.clone(),
                            render_row,
                        )),
                ),
        )
}
pub fn create() -> Rc<AppView> {
    let view = AppView::new(
        MainThreadMarker::new().expect("AppKit main thread"),
        AppOptions {
            size: (1140, 780),
            ..Default::default()
        },
    );
    for (name, preview) in [("Viewfinder", true), ("ScannerControl", false)] {
        view.register_component(
            name,
            Rc::new(move |_| {
                // SAFETY: the Swift factory passes a +1 retained NSView to this owner.
                let native = unsafe { Retained::from_raw(scanner_make_native(preview)) }
                    .expect("native control");
                Box::new(Control(native))
            }),
        );
    }
    view.load(Root::of::<Workspace>().into());
    view
}
