//! Display strings only. Preference keys, file names and wire values stay stable.
use std::{
    collections::HashMap,
    fs, io,
    path::Path,
    sync::{LazyLock, OnceLock, RwLock},
};

fn select(names: impl IntoIterator<Item = impl AsRef<str>>) -> &'static str {
    for name in names {
        let tag = name
            .as_ref()
            .trim()
            .split(['.', '@'])
            .next()
            .unwrap_or_default()
            .replace('_', "-")
            .to_ascii_lowercase();
        let parts: Vec<_> = tag.split('-').take_while(|s| s.len() > 1).collect();
        match parts.first().copied() {
            Some("zh") => {
                return if parts.contains(&"hant")
                    || (!parts.contains(&"hans")
                        && parts.iter().any(|s| matches!(*s, "tw" | "hk" | "mo")))
                {
                    "zh-Hant"
                } else {
                    "zh-Hans"
                };
            }
            Some("ja") => return "ja",
            Some("ko") => return "ko",
            Some("en") => return "en",
            Some("de") => return "de",
            Some("fr") => return "fr",
            Some("es") => return "es",
            _ => {}
        }
    }
    "en"
}

const LANGUAGES: [(&str, &str); 8] = [
    ("zh-Hans", "简体中文"),
    ("zh-Hant", "繁體中文"),
    ("en", "English"),
    ("ja", "日本語"),
    ("ko", "한국어"),
    ("fr", "Français"),
    ("de", "Deutsch"),
    ("es", "Español"),
];

pub fn options() -> Vec<(&'static str, &'static str)> {
    std::iter::once(("system", tr("跟随系统")))
        .chain(LANGUAGES)
        .collect()
}

fn validated(value: &str) -> Option<&'static str> {
    if value == "system" {
        return Some("system");
    }
    LANGUAGES
        .iter()
        .find(|(code, _)| *code == value)
        .map(|entry| entry.0)
}

fn read_preference(root: &Path) -> &'static str {
    fs::read_to_string(root.join("language"))
        .ok()
        .and_then(|s| validated(s.trim()))
        .unwrap_or("system")
}

fn read_saved() -> &'static str {
    crate::settings_home()
        .as_deref()
        .map(read_preference)
        .unwrap_or("system")
}

static PREFERENCE: LazyLock<RwLock<&'static str>> = LazyLock::new(|| RwLock::new(read_saved()));

pub fn preference() -> &'static str {
    *PREFERENCE.read().unwrap()
}

// An already-running stdio server may outlive several app launches.
pub fn reload_preference() {
    *PREFERENCE.write().unwrap() = read_saved();
}

fn persist(root: &Path, code: &str) -> io::Result<&'static str> {
    let valid = validated(code).ok_or(io::ErrorKind::InvalidInput)?;
    fs::create_dir_all(root)?;
    let temp = root.join(format!("language.{}.tmp", std::process::id()));
    fs::write(&temp, valid)?;
    if let Err(error) = fs::rename(&temp, root.join("language")) {
        let _ = fs::remove_file(temp);
        return Err(error);
    }
    Ok(valid)
}

pub fn set_preference(code: &str) -> io::Result<()> {
    let root = crate::settings_home().ok_or(io::ErrorKind::NotFound)?;
    let mut pref = PREFERENCE.write().unwrap();
    *pref = persist(&root, code)?;
    Ok(())
}

pub fn language() -> &'static str {
    static SYSTEM: OnceLock<&str> = OnceLock::new();
    match preference() {
        "system" => SYSTEM.get_or_init(|| match std::env::var("SCANNER_LANG") {
            Ok(value) if !value.trim().is_empty() => select(value.split(':')),
            _ => select(sys_locale::get_locales()),
        }),
        code => code,
    }
}

pub fn catalog(lang: &str) -> &'static str {
    match lang {
        "zh-Hans" => "{}",
        "zh-Hant" => include_str!("../Locales/zh-Hant.json"),
        "ja" => include_str!("../Locales/ja.json"),
        "ko" => include_str!("../Locales/ko.json"),
        "fr" => include_str!("../Locales/fr.json"),
        "es" => include_str!("../Locales/es.json"),
        "de" => include_str!("../Locales/de.json"),
        _ => include_str!("../Locales/en.json"),
    }
}

// Keep borrowed strings valid for controls and jobs even across language switches.
pub fn lookup(key: &str) -> Option<&'static str> {
    static STRINGS: [OnceLock<HashMap<String, String>>; LANGUAGES.len()] =
        [const { OnceLock::new() }; LANGUAGES.len()];
    let lang = language();
    let i = LANGUAGES.iter().position(|entry| entry.0 == lang)?;
    STRINGS[i]
        .get_or_init(|| serde_json::from_str(catalog(lang)).expect("invalid locale"))
        .get(key)
        .map(String::as_str)
}

pub fn tr(key: &'static str) -> &'static str {
    lookup(key).unwrap_or(key)
}

pub fn interpolate(template: &str, values: &[&dyn std::fmt::Display]) -> String {
    let mut parts = template.split('{');
    let mut result = parts.next().unwrap_or_default().to_owned();
    for part in parts {
        if let Some((index, tail)) = part.split_once('}')
            && let Some(value) = index.parse::<usize>().ok().and_then(|i| values.get(i))
        {
            use std::fmt::Write;
            write!(result, "{value}").unwrap();
            result.push_str(tail);
        } else {
            result.push('{');
            result.push_str(part);
        }
    }
    result
}

#[macro_export]
macro_rules! trf {
    ($key:literal, $($arg:expr),+ $(,)?) => {
        $crate::i18n::interpolate($crate::i18n::tr($key), &[$(&($arg)),+])
    };
}

pub fn wide_labels() -> bool {
    !matches!(language(), "zh-Hans" | "zh-Hant")
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn language_round_trip() {
        let dir = std::env::temp_dir().join(format!("scanner-lang-{}", std::process::id()));
        assert_eq!(read_preference(&dir), "system");
        for (code, _) in options() {
            persist(&dir, code).unwrap();
            assert_eq!(read_preference(&dir), code);
        }
        assert!(persist(&dir, "unsupported").is_err());
        assert_eq!(read_preference(&dir), "es");
        fs::write(dir.join("language"), "invalid").unwrap();
        assert_eq!(read_preference(&dir), "system");
        persist(&dir, "system").unwrap();
        assert_eq!(read_preference(&dir), "system");
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn preferred_languages() {
        for (tag, expected) in [
            ("en_GB", "en"),
            ("ko-KR", "ko"),
            ("ja_JP.UTF-8", "ja"),
            ("fr-CA", "fr"),
            ("es-419", "es"),
            ("de_CH@euro", "de"),
            ("zh-Hant-CN", "zh-Hant"),
            ("zh-Hans-HK", "zh-Hans"),
            ("zh_HK", "zh-Hant"),
            ("ZH-tw", "zh-Hant"),
            ("zh-MO", "zh-Hant"),
            ("zh-SG", "zh-Hans"),
            ("zh_CN.UTF-8", "zh-Hans"),
            ("zh", "zh-Hans"),
            ("it-IT", "en"),
            ("C", "en"),
        ] {
            assert_eq!(select([tag]), expected);
        }
        assert_eq!(select(["it", "ja", "fr"]), "ja");
        assert_eq!(select(["en-US", "zh-Hans"]), "en");
        assert_eq!(interpolate("{1}/{0}", &[&2, &"{0}.jpg"]), "{0}.jpg/2");
    }
}
