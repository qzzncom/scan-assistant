use crate::i18n::tr;
use std::{
    fs::{self, OpenOptions},
    io::{self, Write},
    path::{Path, PathBuf},
};

/// Reserve the number with O_EXCL, including when two app instances are saving.
/// Do not overwrite a previous scan even if its original was moved away.
pub fn save_original(folder: &Path, data: &[u8], pdf: bool) -> io::Result<PathBuf> {
    let originals = folder.join("原片");
    fs::create_dir_all(&originals)?;
    for n in 1..=999_999 {
        let name = format!("{n:04}.jpg");
        let file = originals.join(&name);
        if folder.join(&name).try_exists()?
            || (pdf && folder.join(&name).with_extension("pdf").try_exists()?)
        {
            continue;
        }
        match OpenOptions::new().create_new(true).write(true).open(&file) {
            Ok(mut output) => {
                if let Err(err) = output.write_all(data) {
                    let _ = fs::remove_file(&file);
                    return Err(err);
                }
                return Ok(file);
            }
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(e),
        }
    }
    Err(io::Error::other(tr("编号已用完")))
}
