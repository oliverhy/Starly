//! Production view over a file already opened, indexed and generation-checked
//! by the host. No file lookup, checkpoint write, second scan or SQL connection.
use crate::{history, incremental::Index, row::Policy, window, Result, V};
use std::{fs::File, path::Path};

#[derive(Default)]
pub struct IndexedPage {
    index: Index,
    window: window::Window,
}

impl IndexedPage {
    /// The host serializes calls per source and drops this object on any
    /// replacement or prefix mismatch. A page can only extend that prefix.
    pub fn read(
        &mut self,
        file: &File,
        path: &Path,
        args: &V,
        appended: &[u64],
        policy: &mut Policy,
    ) -> Result<V> {
        let base = args["base"].as_u64().ok_or("invalid base")?;
        let end = args["end"].as_u64().ok_or("invalid end")?;
        let offsets = &mut self.index.offsets.detail_offsets;
        let stat = file.metadata().map_err(|_| "missing file")?;
        if !stat.is_file()
            || end > stat.len()
            || end < self.index.end
            || base != offsets.len() as u64
            || offsets.len().saturating_add(appended.len()) > 2_000_000
            || appended.first().is_some_and(|n| *n < self.index.end)
            || appended.last().is_some_and(|n| *n >= end)
            || appended.windows(2).any(|w| w[1] <= w[0])
        {
            return Err("invalid checkpoint");
        }
        offsets.extend_from_slice(appended);
        self.index.end = end;
        let mut cursor = window::Cursor::new(&mut self.window, &self.index, file, path, policy);
        history::page(&mut cursor, args)
    }
}
