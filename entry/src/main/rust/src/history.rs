//! Keep receipt reconciliation and canonical ordering together. ArkTS applies
//! only index references and the few synthesized rows to preserve UI identity.
use crate::{
    merge::{dedup, ended, equivalent, legacy, media, phase, reorder, resolve, Index, Item},
    model::Message as M,
    text::js_space,
};
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};

/// Prove that untouched rows cannot participate in a merge before requesting
/// their bodies. Ambiguous aliases and legacy events use the full resolver.
#[derive(Deserialize)]
struct Keys {
    ids: Vec<String>,
    aliases: Vec<String>,
    owners: Vec<usize>,
    buckets: Vec<String>,
    split: Option<usize>,
    #[serde(default)]
    isolated: Vec<usize>,
}

pub fn overlaps(data: &str) -> Option<String> {
    let input: Keys = serde_json::from_str(data).ok()?;
    if input.aliases.len() != input.owners.len() || input.split.is_some_and(|s| s > input.ids.len())
    {
        return None;
    }
    let mut index = HashMap::with_capacity(input.ids.len() + input.aliases.len());
    let mut matched = Vec::new();
    let mut seen = HashSet::new();
    for (i, id) in input.ids.iter().enumerate() {
        // A protected queue placeholder may stay in the current sequence.
        // Still index its ID so duplicates and cross-links force reconciliation.
        if id.is_empty()
            || (id.starts_with("local-")
                && (i >= input.split.unwrap_or(0) || input.isolated.binary_search(&i).is_err()))
        {
            return Some("null".into());
        }
        if let Some(&first) = index.get(id.as_str()) {
            if let Some(n) = input.split {
                if first >= n || i < n || !seen.insert(first) {
                    return Some("null".into());
                }
            }
            matched.push((first, i));
        } else {
            index.insert(id.as_str(), i);
        }
    }
    for (alias, &owner) in input.aliases.iter().zip(&input.owners) {
        if alias.is_empty() {
            continue;
        }
        let id = input.ids.get(owner)?;
        if id.starts_with("local-") || alias.starts_with("local-") {
            return Some("null".into());
        }
        if let Some(other) = index.insert(alias.as_str(), owner) {
            if &input.ids[other] != id {
                return Some("null".into());
            }
        }
    }
    // Different IDs in the same role/turn/second can still match a legacy
    // hash. An exact repeat of the same ID is already accounted for above.
    if input.ids.iter().any(|id| legacy(id)) {
        if input.buckets.len() != input.ids.len() {
            return Some("null".into());
        }
        let mut hashes = HashMap::new();
        for (id, key) in input.ids.iter().zip(&input.buckets) {
            if !key.is_empty() && legacy(id) {
                hashes.insert(key, id);
            }
        }
        for (id, key) in input.ids.iter().zip(&input.buckets) {
            if hashes.get(key).is_some_and(|owner| *owner != id) {
                return Some("null".into());
            }
        }
    }
    serde_json::to_string(&matched).ok()
}

#[derive(Deserialize, Default)]
#[serde(default, rename_all = "camelCase")]
struct Batch {
    rows: Vec<M>,
    indices: Vec<usize>,
    count: usize,
    base: u32,
    split: usize,
    protected: HashSet<String>,
    authoritative: bool,
}

#[derive(Serialize, Default)]
#[serde(rename_all = "camelCase")]
struct Plan {
    // Non-negative references address input rows; negative ones address edits.
    order: Vec<i64>,
    edits: Vec<M>,
    additions: Vec<usize>,
    linked: Vec<(usize, i64)>,
    positions: Vec<(String, usize)>,
    repaired_body: bool,
    changed: bool,
    renamed: Vec<(String, String)>,
    tail: HashSet<String>,
}
impl Plan {
    fn reference(&mut self, item: Item) -> i64 {
        match item {
            Item::Borrowed(row) => row.slot as i64,
            Item::Owned(row) => {
                self.edits.push(*row);
                -(self.edits.len() as i64)
            }
        }
    }
    fn project(&mut self, items: Vec<Item>) {
        for item in items {
            let r = self.reference(item);
            self.order.push(r);
        }
    }
}

fn older(current: &[M], page: &[M], protected: &HashSet<String>) -> Plan {
    let items = dedup(page, &[], protected);
    let mut result = Plan::default();
    let mut known = Index::default();
    let visible: Vec<_> = current.iter().map(Item::Borrowed).collect();
    let mut buckets: HashMap<_, Vec<usize>> = HashMap::new();
    let group = |m: &M| (m.turn_id.clone(), m.role.clone(), m.timestamp.to_bits());
    for (i, row) in visible.iter().enumerate() {
        known.remember(row, i);
        if row.role != "activity" && row.timestamp > 0. {
            buckets.entry(group(row)).or_default().push(i);
        }
    }
    let mut linked: HashMap<usize, M> = HashMap::new();
    for (j, m) in items.iter().enumerate() {
        let slot = known.find(&visible, m).or_else(|| {
            let indices = buckets.get(&group(m))?;
            indices
                .iter()
                .copied()
                .find(|&i| equivalent(&current[i], m))
        });
        let Some(i) = slot else {
            result.additions.push(j);
            continue;
        };
        let saved = linked.get(&i).unwrap_or(&current[i]);
        // An overlapping history page can be the only record of a missed
        // terminal event. Never infer a match from a caption or timestamp.
        if saved.role == "activity"
            && m.role == "activity"
            && saved.id == m.id
            && !saved.turn_id.is_empty()
            && saved.turn_id == m.turn_id
            && !saved.activity_kind.is_empty()
            && saved.activity_kind == m.activity_kind
            && saved.activity_status == "running"
            && ended(&m.activity_status)
        {
            let mut updated = saved.clone();
            updated.activity_status.clone_from(&m.activity_status);
            if !m.text.is_empty() {
                updated.text.clone_from(&m.text);
            }
            if !m.activity_detail.is_empty() {
                updated.activity_detail.clone_from(&m.activity_detail);
            }
            updated.activity_detail_version =
                saved.activity_detail_version.max(m.activity_detail_version);
            if media(m) || (m.image_count > 0 && m.image_count != saved.count()) {
                updated.images.clone_from(&m.images);
                updated.resources.clone_from(&m.resources);
                updated.image_count = m.image_count;
            }
            if !m.render_key.is_empty() {
                updated.render_key.clone_from(&m.render_key);
            }
            if matches!(saved.turn_state.as_str(), "" | "active") && !m.turn_state.is_empty() {
                updated.turn_state.clone_from(&m.turn_state);
            }
            linked.insert(i, updated);
            result.repaired_body = true;
        } else if saved.role == "assistant"
            && m.role == "assistant"
            && !saved.turn_id.is_empty()
            && saved.turn_id == m.turn_id
            && phase(saved, m)
            && saved.turn_state == "active"
            && m.turn_state == "completed"
            && !saved.text.trim_matches(js_space).is_empty()
            && m.text.starts_with(&saved.text)
        {
            let replace = media(m) || (m.image_count > 0 && m.image_count != saved.count());
            let mut updated = saved.clone();
            if replace {
                updated.images.clone_from(&m.images);
                updated.resources.clone_from(&m.resources);
                updated.image_count = m.image_count;
            }
            updated.retained_media = !replace && (media(saved) || saved.image_count > 0);
            updated.text.clone_from(&m.text);
            updated.render_key.clone_from(&m.render_key);
            if !m.phase.is_empty() {
                updated.phase.clone_from(&m.phase);
            }
            updated.turn_state.clone_from(&m.turn_state);
            linked.insert(i, updated);
            result.repaired_body = true;
        }
        for id in std::iter::once(&m.id).chain(&m.aliases) {
            if id.is_empty()
                || known.positions.contains_key(id.as_str())
                || id.starts_with("local-")
            {
                continue;
            }
            linked
                .entry(i)
                .or_insert_with(|| current[i].clone())
                .aliases
                .push(id.clone());
            known.positions.insert(id.clone().into(), i);
        }
    }
    result.positions = known
        .positions
        .into_iter()
        .map(|(k, i)| (k.into_owned(), i))
        .collect();
    for (i, row) in linked {
        result.edits.push(row);
        result.linked.push((i, -(result.edits.len() as i64)));
    }
    result.project(items);
    result
}

#[derive(Deserialize)]
struct Window {
    #[serde(default)]
    allow_prefix: bool,
    count: usize,
    before: usize,
    anchors: Vec<i64>,
    additions: Vec<usize>,
}
pub fn insert(data: &str) -> Option<String> {
    let w: Window = serde_json::from_str(data).ok()?;
    if w.before > w.count
        || w.count > 1_000_000
        || w.anchors.iter().any(|&n| n < -1 || n >= w.count as i64)
    {
        return None;
    }
    let mut missing: HashSet<_> = w.additions.into_iter().collect();
    let mut slot = w
        .before
        .max((w.anchors.iter().copied().max().unwrap_or(-1) + 1) as usize);
    let mut groups: HashMap<_, Vec<i64>> = HashMap::new();
    for (j, &anchor) in w.anchors.iter().enumerate().rev() {
        if anchor >= 0 {
            slot = anchor as usize;
        } else if missing.remove(&j) {
            groups.entry(slot).or_default().push(-(j as i64) - 1);
        }
    }
    if w.allow_prefix && groups.len() == 1 && groups.contains_key(&0) {
        return Some("prefix".into());
    }
    let mut order = Vec::with_capacity(w.count + w.anchors.len());
    for i in 0..=w.count {
        if let Some(block) = groups.remove(&i) {
            order.extend(block.into_iter().rev());
        }
        if i < w.count {
            order.push(i as i64);
        }
    }
    serde_json::to_string(&order).ok()
}

fn local(m: &M) -> bool {
    m.id.starts_with("local-")
}
fn queued(m: &M) -> bool {
    local(m) && m.role == "user" && matches!(m.delivery_state.as_str(), "queued" | "native_queued")
}

fn pending(rows: &[Item], m: &M, protected: &HashSet<String>) -> Option<usize> {
    if local(m) || m.role != "user" || m.count() != 0 || m.timestamp <= 0.0 {
        return None;
    }
    let mut candidate = None;
    for (i, row) in rows.iter().enumerate().rev() {
        if row.role != "user" {
            continue;
        }
        if !local(row) {
            if row.id == m.id
                || row.aliases.contains(&m.id)
                || m.aliases.contains(&row.id)
                || (!row.turn_id.is_empty()
                    && row.turn_id == m.turn_id
                    && row.aliases.iter().any(|a| m.aliases.contains(a)))
            {
                return None;
            }
            continue;
        }
        if protected.contains(&row.id)
            || !matches!(row.delivery_state.as_str(), "" | "sent")
            || row.timestamp <= 0.0
            || !(-2.0..=180.0).contains(&(m.timestamp - row.timestamp))
            || row.count() != 0
        {
            continue;
        }
        let text = row.text.trim_matches(js_space);
        if !text.is_empty() && text != "图片" && text == m.text.trim_matches(js_space) {
            if candidate.is_some() {
                return None;
            }
            candidate = Some(i);
        }
    }
    candidate
}

fn same(a: &M, b: &M) -> bool {
    a.id == b.id
        && a.role == b.role
        && a.aliases == b.aliases
        && a.phase == b.phase
        && a.text == b.text
        && a.timestamp == b.timestamp
        && a.turn_id == b.turn_id
        && a.turn_state == b.turn_state
        && a.delivery_state == b.delivery_state
        && a.retained_media == b.retained_media
        && a.activity_kind == b.activity_kind
        && a.activity_status == b.activity_status
        && a.activity_detail == b.activity_detail
        && a.activity_detail_version == b.activity_detail_version
        && a.images == b.images
        && a.image_count == b.image_count
        && a.resources == b.resources
}

fn find(rows: &[Item], idx: &Index, m: &M, legacy_seconds: &HashSet<u64>) -> Option<usize> {
    let hint = idx.positions.get(m.id.as_str()).copied();
    if hint.is_some_and(|i| rows[i].id == m.id) {
        return hint;
    }
    if hint.is_none()
        && !m
            .aliases
            .iter()
            .any(|a| idx.positions.contains_key(a.as_str()))
        && (m.role == "activity"
            || (!legacy_seconds.contains(&m.timestamp.to_bits()) && !legacy(&m.id)))
    {
        return None;
    }
    if let Some(slot) = rows.iter().position(|a| a.id == m.id) {
        return Some(slot);
    }
    if local(m) {
        return None;
    }
    for a in &m.aliases {
        if let Some(i) = rows.iter().position(|r| r.id == *a) {
            return Some(i);
        }
    }
    rows.iter().position(|r| equivalent(r, m))
}

fn latest(current: &[M], page: &[M], protected: &HashSet<String>, authoritative: bool) -> Plan {
    let mut plan = Plan::default();
    let mut rows = dedup(current, &[], protected);
    plan.changed = rows.len() != current.len();
    let mut index = Index::default();
    let mut legacy_seconds = HashSet::new();
    let record = |m: &M, seconds: &mut HashSet<u64>| {
        if m.role != "activity" && legacy(&m.id) {
            seconds.insert(m.timestamp.to_bits());
        }
    };
    for (i, m) in rows.iter().enumerate() {
        index.remember(m, i);
        record(m, &mut legacy_seconds);
    }
    let mut right_index = 0;
    let mut right = None;
    for (k, next) in page.iter().enumerate() {
        let hit = find(&rows, &index, next, &legacy_seconds)
            .filter(|&i| local(next) || !local(&rows[i]))
            .or_else(|| pending(&rows, next, protected));
        if let Some(i) = hit {
            let old = &rows[i];
            let updated = resolve(
                old.clone(),
                Item::Borrowed(next),
                Some((&rows, i, &index.positions)),
            );
            if !same(old, &updated) {
                if old.id != updated.id {
                    if plan.tail.remove(&old.id) {
                        plan.tail.insert(updated.id.clone());
                    }
                    plan.renamed.push((old.id.clone(), updated.id.clone()));
                }
                rows[i] = updated;
                index.remember(&rows[i], i);
                record(&rows[i], &mut legacy_seconds);
                plan.changed = true;
            }
            continue;
        }
        if k >= right_index {
            right_index = k + 1;
            right = None;
            while right_index < page.len() {
                right = find(&rows, &index, &page[right_index], &legacy_seconds);
                if right.is_some() {
                    break;
                }
                right_index += 1;
            }
        }
        let mut slot = right.unwrap_or(rows.len());
        right = right.map(|i| i + 1);
        if slot == rows.len() {
            for prior in page[..k].iter().rev() {
                let anchor = index
                    .positions
                    .get(prior.id.as_str())
                    .copied()
                    .filter(|&i| rows[i].id == prior.id)
                    .or_else(|| rows.iter().position(|r| r.id == prior.id))
                    .or_else(|| rows.iter().position(|r| r.aliases.contains(&prior.id)));
                if let Some(i) = anchor {
                    slot = i + 1;
                    break;
                }
            }
            if next.role == "user" && !next.turn_id.is_empty() {
                if let Some(first) = rows.iter().position(|r| r.turn_id == next.turn_id) {
                    slot = slot.min(first);
                }
            }
            if slot == rows.len()
                && (authoritative || (next.role != "user" && !next.turn_id.is_empty()))
            {
                let mut before = slot;
                while before > 0 && queued(&rows[before - 1]) {
                    before -= 1;
                }
                if authoritative || (before > 0 && rows[before - 1].turn_id == next.turn_id) {
                    slot = before;
                }
            }
        }
        if !local(next) && !next.id.is_empty() && rows[slot..].iter().all(|r| local(r)) {
            plan.tail.insert(next.id.clone());
        }
        rows.insert(slot, Item::Borrowed(next));
        index.remember(&rows[slot], slot);
        record(next, &mut legacy_seconds);
        plan.changed = true;
    }
    if authoritative && reorder(&mut rows, page) {
        plan.changed = true;
    }
    if plan.changed {
        plan.project(crate::merge::normalize(rows, protected));
    }
    plan
}

#[derive(Default)]
pub struct History {
    rows: Vec<M>,
    generation: u32,
}
impl History {
    pub fn request(&mut self, op: &str, data: &str) -> Option<String> {
        let batch: Batch = serde_json::from_str(data).ok()?;
        if batch.split > batch.count
            || batch.rows.len() != batch.indices.len()
            || (batch.base != 0 && self.generation != batch.base)
        {
            return None;
        }
        if batch.base == 0 {
            self.rows.clear();
        }
        self.rows.truncate(batch.count);
        for (i, mut m) in batch.indices.into_iter().zip(batch.rows) {
            m.slot = i;
            if i == self.rows.len() {
                self.rows.push(m);
            } else if i < self.rows.len() {
                self.rows[i] = m;
            } else {
                return None;
            }
        }
        if self.rows.len() != batch.count {
            return None;
        }
        self.generation = batch.base.checked_add(1)?;
        let (prior, page) = self.rows.split_at(batch.split);
        let plan = match op {
            "dedup" => {
                let mut p = Plan::default();
                p.project(dedup(prior, page, &batch.protected));
                p
            }
            "resolve" if self.rows.len() == 2 => {
                let mut p = Plan::default();
                p.project(vec![resolve(
                    Item::Borrowed(&self.rows[0]),
                    Item::Borrowed(&self.rows[1]),
                    None,
                )]);
                p
            }
            "older" => older(prior, page, &batch.protected),
            "latest" => latest(prior, page, &batch.protected, batch.authoritative),
            _ => return None,
        };
        serde_json::to_string(&plan).ok()
    }
}
