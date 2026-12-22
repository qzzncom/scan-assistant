//! UI description with stable keys, so changing a slider or receiving a
//! camera update never tears down the viewfinder or the current controls.
use crate::i18n::tr;
use crate::model::{Model, Workflow};
use crate::trf;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

#[derive(Clone, PartialEq, Serialize, Deserialize)]
pub struct Row {
    pub key: String,
    pub title: String,
    pub controls: Vec<Value>,
    pub height: u32,
}
fn row(title: &str, controls: Vec<Value>) -> Row {
    Row {
        key: controls[0]["id"].as_str().unwrap().into(),
        title: title.into(),
        controls,
        height: 32,
    }
}
fn button(id: &str, title: &str, enabled: bool) -> Value {
    json!({"id":id,"kind":"button","title":title,"enabled":enabled})
}
fn primary(title: &str, enabled: bool) -> Value {
    json!({"id":"primary","kind":"primary","title":title,"enabled":enabled})
}
fn toggle(id: &str, title: &str, value: bool, enabled: bool) -> Row {
    row(
        title,
        vec![
            json!({"id":id,"kind":"toggle","title":title,"value":value,"enabled":enabled,"width":44}),
        ],
    )
}
fn choices(
    id: &str,
    title: &str,
    value: &str,
    items: &[(&str, &str)],
    segments: bool,
    enabled: bool,
) -> Row {
    row(
        if segments { "" } else { title },
        vec![
            json!({"id":id,"title":title,"kind":if segments {"segments"}else{"choice"},"items":items,"value":value,"enabled":enabled}),
        ],
    )
}
#[derive(Clone, PartialEq, Serialize, Deserialize)]
pub struct Section {
    pub title: String,
    pub rows: Vec<Row>,
    pub hint: String,
}
#[derive(Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Screen {
    pub sections: Vec<Section>,
    pub buttons: Vec<Row>,
    pub note: String,
}

impl Model {
    pub fn screen(&self) -> Screen {
        let p = &self.prefs;
        let s = &self.status;
        let edit = !self.locked();
        let mut screen = Screen::default();
        let sections = &mut screen.sections;
        let buttons = &mut screen.buttons;
        if p.book() {
            sections.push(Section {
                title: tr("页面").into(),
                rows: vec![
                    choices(
                        "layout",
                        tr("页面布局"),
                        &p.book_layout,
                        &[
                            ("auto", tr("自动识别")),
                            ("book", tr("书本双页")),
                            ("single", tr("单页")),
                            ("sheets", tr("多张纸")),
                        ],
                        false,
                        edit,
                    ),
                    choices(
                        "color",
                        tr("输出色彩"),
                        &p.book_color,
                        &[
                            ("color", tr("原彩")),
                            ("gray", tr("灰度")),
                            ("bw", tr("黑白增强")),
                        ],
                        true,
                        edit,
                    ),
                ],
                hint: match p.book_layout.as_str() {
                    "book" => tr("拍全书脊和左右页，看到两侧对勾再翻页。"),
                    "sheets" => tr("纸张之间留出空隙，按行从左到右收录。"),
                    _ => tr("露出纸边，看到绿色对勾后再换页。"),
                }
                .into(),
            });
            if s.selected > 0 {
                let e = s.editable();
                buttons.push(row(
                    "",
                    vec![
                        json!({"id":"openPage","title":trf!("第 {0} 页", s.selected),"enabled":true,"kind":"button","width":82}),
                        button("previous", tr("前移"), e && s.selected > 1),
                        button("next", tr("后移"), e && s.selected < s.count),
                        button("rescan", tr("重扫"), e),
                        button("remove", tr("移除"), e),
                    ],
                ));
            }
            screen.note = if s.phase == "idle" {
                s.message.clone()
            } else {
                s.book_message.clone()
            };
            if !s.target.is_empty() {
                screen.note = format!("{}\n{}", s.target, screen.note);
            }
            if s.pending > 0 {
                screen.note.push_str(&trf!(" · 处理中 {0}", s.pending));
            }
            if s.phase == "exporting" {
                screen
                    .note
                    .push_str(&format!("  {:.0}%", 100. * s.progress));
            }
            let mut actions = vec![];
            match s.phase.as_str() {
                "idle" => actions.push(primary(tr("开始智能连扫"), self.can_primary())),
                "paused" => actions.push(primary(
                    if s.target.is_empty() {
                        tr("继续扫描")
                    } else {
                        tr("开始重扫")
                    },
                    self.can_primary(),
                )),
                "scanning" => actions.push(primary(tr("暂停"), self.can_primary())),
                _ => {}
            }
            if !s.target.is_empty() && s.phase == "paused" {
                actions.push(button("cancelRescan", tr("取消重扫"), !s.removing));
            } else if matches!(s.phase.as_str(), "scanning" | "paused" | "disconnected") {
                actions.push(button("export", tr("导出 PDF"), s.can_export()));
            }
            if !actions.is_empty() {
                buttons.push(row("", actions));
            }
            if matches!(s.phase.as_str(), "paused" | "disconnected") {
                let mut extra = vec![button("newBook", tr("新建扫描"), !s.removing)];
                if s.has_pdf {
                    extra.push(button("openPdf", tr("打开 PDF"), true));
                }
                buttons.push(row("", extra));
            }
        } else {
            let mut crop = vec![];
            if p.workflow == Workflow::Timed {
                crop.push(row(tr("拍摄间隔"),vec![json!({"id":"seconds","title":tr("间隔秒数"),"kind":"stepper","enabled":edit,"value":p.seconds})]));
            }
            let mut items = vec![
                ("automatic", tr("自动裁边")),
                ("manual", tr("手动框选")),
                ("freehand", tr("自由圈选")),
            ];
            if !p.requires_paper() {
                items.push(("full", tr("完整画面")));
            }
            items.extend([
                ("vision", tr("矩形检测")),
                ("paperContour", tr("纸张外轮廓")),
            ]);
            crop.push(choices(
                "crop",
                tr("裁切范围"),
                p.crop(),
                &items,
                false,
                edit,
            ));
            if p.crop() == "manual" {
                crop.push(toggle("lock", tr("锁定 A4 比例"), p.lock, edit));
                if p.lock {
                    crop.push(choices(
                        "orientation",
                        tr("纸张方向"),
                        &p.orientation,
                        &[("portrait", tr("竖版")), ("landscape", tr("横版"))],
                        true,
                        edit,
                    ));
                }
                crop.push(row(
                    "",
                    vec![
                        button("setDefault", tr("设为默认框"), edit),
                        button("reset", tr("重置框"), edit),
                    ],
                ));
            }
            if p.crop() == "freehand" {
                crop.push(row(
                    tr("圈外填白"),
                    vec![button("clear", tr("清除圈选"), edit && s.has_selection)],
                ));
            }
            sections.push(Section {
                title: tr("取景").into(),
                rows: crop,
                hint: String::new(),
            });

            let mut image = vec![choices(
                "style",
                tr("处理方式"),
                if p.white() { "white" } else { &p.enhancement },
                &[
                    ("white", tr("纸面净白")),
                    ("homework", tr("彩色增强")),
                    ("scan", tr("黑白扫描")),
                    ("autoPaper", tr("自动亮度")),
                    ("none", tr("保留原色")),
                ],
                false,
                edit,
            )];
            let mut hint = String::new();
            if p.white() {
                image.push(choices(
                    "white",
                    tr("净白算法"),
                    &p.enhancement,
                    &[
                        ("smartPage", tr("智能展平")),
                        ("whiteEstimated", tr("背景估计")),
                        ("whiteReference", tr("白纸参考")),
                    ],
                    false,
                    edit,
                ));
                image.push(choices(
                    "tone",
                    tr("笔迹处理"),
                    if p.smart() {
                        &p.smart_tone
                    } else {
                        &p.whitening_tone
                    },
                    &[
                        ("soft", tr("保留浅字")),
                        (
                            "strong",
                            if p.smart() {
                                tr("去透字")
                            } else {
                                tr("强净白")
                            },
                        ),
                    ],
                    true,
                    edit,
                ));
                let value = 100.
                    * if p.smart() {
                        p.smart_strength
                    } else {
                        p.whitening_strength
                    };
                image.push(row(tr("净白强度"),vec![json!({"id":"strength","title":tr("净白强度"),"kind":"slider","value":value.round(),"enabled":edit})]));
                if p.enhancement == "whiteReference" {
                    image.push(row(
                        if s.has_reference {
                            tr("已校准")
                        } else {
                            tr("未校准")
                        },
                        vec![button(
                            "calibrateWhite",
                            tr("白纸校准…"),
                            edit && s.ready && self.selection_ready(),
                        )],
                    ));
                    if !s.has_reference {
                        hint = tr("请铺好白纸并校准，机位和灯光保持不变。").into();
                    }
                }
            }
            let flatten = p.smart() && p.crop() != "freehand";
            let deskew = !p.smart() && !matches!(p.crop(), "full" | "manual" | "freehand");
            if flatten || deskew || !p.white() {
                image.push(row("",vec![json!({"id":"advanced","kind":"disclosure","title":tr("高级选项"),"value":self.advanced,"enabled":edit})]));
                if self.advanced {
                    if flatten {
                        image.push(toggle(
                            "flatten",
                            tr("按文字行校正弯曲"),
                            p.smart_flatten,
                            edit,
                        ));
                    }
                    if deskew {
                        image.push(toggle("deskew", tr("文字行纠偏"), p.text_deskew, edit));
                    }
                    if !p.white() {
                        image.push(toggle(
                            "flat",
                            tr("A4 光照补偿"),
                            p.flat_enabled && s.has_flat,
                            edit && s.has_flat,
                        ));
                        image.push(row(
                            "",
                            vec![button(
                                "calibrateFlat",
                                tr("校准 A4 光照…"),
                                edit && s.ready,
                            )],
                        ));
                    }
                }
            }
            sections.push(Section {
                title: tr("图像").into(),
                rows: image,
                hint,
            });
            screen.note = s.message.clone();
            let mut actions = vec![];
            if !self.active {
                actions.push(button("preview", tr("预览效果"), self.can_preview()));
            }
            actions.push(primary(
                if self.active {
                    tr("停止连拍")
                } else if p.workflow == Workflow::Single {
                    tr("拍一张")
                } else {
                    tr("开始连拍")
                },
                self.can_primary(),
            ));
            buttons.push(row("", actions));
        }
        let mut folder = vec![];
        if !s.folder.is_empty() {
            folder.push(json!({"id":"openFolder","kind":"folder","title":s.folder,"enabled":true}));
        }
        if !p.book() || !s.book_folder {
            let mut choose = button(
                "chooseFolder",
                if s.folder.is_empty() {
                    tr("选择保存文件夹…")
                } else {
                    tr("更改…")
                },
                self.can_choose(),
            );
            if !s.folder.is_empty() {
                choose["width"] = json!(if crate::i18n::wide_labels() { 98 } else { 72 });
            }
            folder.push(choose);
        }
        let mut output = vec![row("", folder)];
        if !p.book() {
            output.push(toggle("pdf", tr("同时保存单页 PDF"), p.pdf, edit));
            if p.workflow == Workflow::Single {
                output.push(toggle(
                    "copy",
                    tr("复制到剪贴板"),
                    p.copy_after_capture,
                    edit,
                ));
            }
        }
        sections.push(Section {
            title: tr("保存").into(),
            rows: output,
            hint: String::new(),
        });
        let info = &s.organizer;
        let count = crate::organizer::available(info, p.book(), s.count);
        let external = info["external"].as_u64().unwrap_or(0) > 0;
        let idle = info["running"] != true;
        let mut rows = vec![choices(
            "organizeTask",
            tr("任务"),
            info["task"].as_str().unwrap_or("audit"),
            &crate::organizer::tasks(),
            false,
            idle,
        )];
        let label = if external {
            tr("返回本次扫描")
        } else {
            tr("选已有扫描…")
        };
        let run = if !idle {
            tr("整理中…").to_string()
        } else if count == 0 {
            tr("开始整理").to_string()
        } else {
            trf!("整理 {0} 页", count)
        };
        rows.push(row(
            "",
            vec![
                button(
                    if external {
                        "organizeReset"
                    } else {
                        "organizePick"
                    },
                    label,
                    idle && edit,
                ),
                button("organize", &run, idle && edit && count > 0),
            ],
        ));
        rows.push(toggle(
            "organizeAuto",
            tr("自动检查新成片"),
            info["auto"] == true,
            true,
        ));
        if info["hasReport"] == true {
            let mut actions = vec![
                button("organizeOpen", tr("查看报告"), true),
                button("organizeShow", tr("结果文件夹"), true),
            ];
            if info["summary"]["best"].is_object() {
                actions.push(button("organizeApply", tr("采用参数"), edit && !p.book()));
            }
            rows.push(row("", actions));
        }
        let mut hints = vec![];
        if external {
            hints.push(tr("正在处理所选文件夹"))
        }
        let note = info["note"].as_str().unwrap_or("");
        if !note.is_empty() {
            hints.push(note)
        }
        let quality = info["quality"].as_str().unwrap_or("");
        if info["retake"] == true && idle && !external && !s.busy && !self.active {
            if !screen.note.is_empty() {
                screen.note.push('\n');
            }
            screen.note.push_str(quality);
        }
        if !quality.is_empty() && idle && !external {
            hints.push(quality)
        }
        if hints.is_empty() {
            hints.push(tr("按当前页序整理。结果另存，原片不变。"))
        }
        sections.push(Section {
            title: tr("智能整理").into(),
            rows,
            hint: hints.join(" · "),
        });
        screen
    }
}
