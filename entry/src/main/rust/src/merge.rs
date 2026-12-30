// Shared by the app and the offline reference harness.
//! Index direct IDs before aliases, resolve media and turn state separately
//! from identity, then use the new snapshot as ordering anchors.
use crate::{model::Message as M, text::js_space};
use std::{
    borrow::Cow,
    collections::{HashMap, HashSet},
};

pub(crate) fn legacy(id: &str) -> bool {
    id.len() == 24
        && id
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}
fn settled(s: &str) -> bool {
    matches!(
        s,
        "completed" | "failed" | "interrupted" | "cancelled" | "canceled"
    )
}
pub(crate) fn ended(s: &str) -> bool {
    matches!(s, "completed" | "failed" | "incomplete")
}
fn command(m: &M) -> bool {
    m.role == "activity" && m.activity_kind == "command"
}
pub(crate) fn media(m: &M) -> bool {
    !m.images.is_empty() || !m.resources.is_empty()
}
pub(crate) fn phase(a: &M, b: &M) -> bool {
    a.phase.is_empty() || b.phase.is_empty() || a.phase == b.phase
}

pub(crate) fn equivalent(a: &M, b: &M) -> bool {
    if a.aliases.contains(&b.id) || b.aliases.contains(&a.id) {
        return true;
    }
    if a.role == "activity" || a.role != b.role || a.turn_id != b.turn_id || !phase(a, b) {
        return false;
    }
    if a.role == "assistant"
        && !a.turn_id.is_empty()
        && a.aliases
            .iter()
            .any(|id| !id.is_empty() && b.aliases.contains(id))
        && !a.text.trim_matches(js_space).is_empty()
        && !b.text.trim_matches(js_space).is_empty()
        && (a.text.starts_with(&b.text) || b.text.starts_with(&a.text))
    {
        return true;
    }
    (legacy(&a.id) || legacy(&b.id))
        && !a.id.starts_with("local-")
        && !b.id.starts_with("local-")
        && a.text == b.text
        && a.timestamp > 0.0
        && a.timestamp == b.timestamp
        && a.count() == b.count()
        && a.images == b.images
        && a.resources == b.resources
}

// Box the rare repaired row, not the ordinary snapshot. Keeping a full
// Message inline in Cow made even the unchanged path copy hundreds of bytes.
#[derive(Clone, serde::Serialize)]
#[serde(untagged)]
pub enum Item<'a> {
    Borrowed(&'a M),
    Owned(Box<M>),
}
impl std::ops::Deref for Item<'_> {
    type Target = M;
    fn deref(&self) -> &M {
        match self {
            Self::Borrowed(m) => m,
            Self::Owned(m) => m,
        }
    }
}
pub(crate) type Positions<'a> = HashMap<Cow<'a, str>, usize>;
pub(crate) fn resolve<'a>(
    prev: Item<'a>,
    next: Item<'a>,
    peers: Option<(&[Item], usize, &Positions)>,
) -> Item<'a> {
    let (a, b) = (&*prev, &*next);
    if a.id.starts_with("local-") {
        return next;
    }
    if b.id.starts_with("local-") {
        return prev;
    }
    let same = !a.turn_id.is_empty() && a.turn_id == b.turn_id;
    let reply = same && a.role == "assistant" && b.role == "assistant" && phase(a, b);
    let cmd = same && command(a) && command(b);
    let stale_reply = reply
        && settled(&a.turn_state)
        && (b.turn_state == "active"
            || (b.turn_state.is_empty()
                && !b.text.is_empty()
                && a.text.len() > b.text.len()
                && a.text.starts_with(&b.text)));
    let activity = same
        && a.role == "activity"
        && b.role == "activity"
        && !a.activity_kind.is_empty()
        && a.activity_kind == b.activity_kind
        && a.id == b.id;
    let stale = stale_reply
        || ((cmd || activity) && b.activity_status == "running" && ended(&a.activity_status));
    let repeated = a.retained_media
        && a.text == b.text
        && (a.render_key.is_empty() || b.render_key.is_empty() || a.render_key == b.render_key);
    let changed = reply && b.image_count > 0 && b.image_count != a.count();
    let extend_media = reply
        && !changed
        && (!settled(&a.turn_state) || repeated)
        && (media(a) || (a.image_count > 0 && b.image_count == 0))
        && !media(b)
        && !a.text.trim_matches(js_space).is_empty()
        && b.text.starts_with(&a.text);
    if a.id == b.id
        && a.aliases.is_empty()
        && !stale
        && !extend_media
        && (!reply || peers.is_none() || b.aliases.is_empty())
    {
        return next;
    }
    let keep = if a.id == b.id {
        stale
    } else {
        a.aliases.contains(&b.id) || (!b.aliases.contains(&a.id) && legacy(&b.id) && !legacy(&a.id))
    };
    let (p, o) = if keep { (a, b) } else { (b, a) };
    let mut aliases = Vec::new();
    for alias in p
        .aliases
        .iter()
        .chain(&o.aliases)
        .chain(std::iter::once(&o.id))
    {
        if !alias.is_empty() && *alias != p.id && !aliases.contains(alias) {
            aliases.push(alias.clone());
        }
    }
    if let Some((peers, slot, index)) = peers {
        if reply && (a.id == b.id || b.aliases.contains(&a.id)) {
            for alias in &b.aliases {
                if *alias == a.id
                    || a.aliases.contains(alias)
                    || !index.contains_key(alias.as_str())
                {
                    continue;
                }
                if peers
                    .iter()
                    .enumerate()
                    .any(|(j, m)| j != slot && m.aliases.contains(alias) && equivalent(m, b))
                {
                    aliases.retain(|s| s != alias);
                }
            }
        }
    }
    let linked = p.id != o.id && (p.aliases.contains(&o.id) || o.aliases.contains(&p.id));
    let outcome =
        linked && settled(&o.turn_state) && (media(o) || !o.text.trim_matches(js_space).is_empty());
    let edit = linked
        && keep
        && !o.turn_state.is_empty()
        && o.turn_state == p.turn_state
        && ((media(o) && o.text == p.text) || (!o.text.is_empty() && !p.text.starts_with(&o.text)));
    let extends = (linked || (!media(p) && p.image_count == 0))
        && o.text.starts_with(&p.text)
        && (o.text.len() > p.text.len() || o.turn_state == "completed" || (!media(p) && media(o)));
    let carry = reply
        && p.id != o.id
        && if changed && !stale_reply && a.text == b.text {
            keep
        } else {
            edit || (stale_reply && !keep) || (!settled(&p.turn_state) && (outcome || extends))
        };
    let (body, twin) = if carry { (o, p) } else { (p, o) };
    let incoming = std::ptr::eq(body, b);
    let attach = (incoming && extend_media)
        || (reply
            && linked
            && media(twin)
            && !media(body)
            && (body.image_count == 0 || body.image_count == twin.count())
            && (body.text == twin.text
                || (!twin.text.is_empty() && body.text.starts_with(&twin.text)))
            && (incoming || !settled(&body.turn_state) || settled(&twin.turn_state)));
    let finish = cmd && linked && p.activity_status == "running" && ended(&o.activity_status);
    if !carry
        && !attach
        && !finish
        && aliases.len() == p.aliases.len()
        && p.aliases.iter().all(|id| aliases.contains(id))
    {
        return if keep { prev } else { next };
    }
    let mut m = body.clone();
    if attach {
        m.image_count = twin.image_count;
        m.images.clone_from(&twin.images);
        m.resources.clone_from(&twin.resources);
        m.retained_media = true;
    }
    m.id.clone_from(&p.id);
    if carry && m.phase.is_empty() {
        m.phase.clone_from(&p.phase);
    }
    if finish {
        m.activity_status.clone_from(&o.activity_status);
        m.text.clone_from(&o.text);
        if !o.activity_detail.is_empty() {
            m.activity_detail.clone_from(&o.activity_detail);
        }
        if settled(&o.turn_state) {
            m.turn_state.clone_from(&o.turn_state);
        }
    }
    m.aliases = aliases;
    Item::Owned(Box::new(m))
}

fn visible(all: Vec<Item<'_>>) -> Vec<Item<'_>> {
    let mut cover = HashMap::new();
    for (i, m) in all.iter().enumerate() {
        if command(m) && m.id.starts_with("activity-item-") {
            for id in &m.aliases {
                if id.starts_with("activity-command-") {
                    cover.insert(id, i);
                }
            }
        }
    }
    if cover.is_empty() {
        return all;
    }
    let mut changes = HashMap::new();
    let mut kept = Vec::with_capacity(all.len());
    for (i, m) in all.iter().enumerate() {
        if let Some(&j) = cover.get(&m.id).filter(|_| command(m)) {
            if all[j].activity_status == "running" && m.activity_status != "running" {
                let p = changes.remove(&j).unwrap_or_else(|| all[j].clone());
                changes.insert(j, resolve(p, m.clone(), None));
            }
        } else {
            kept.push(i);
        }
    }
    kept.into_iter()
        .map(|i| changes.remove(&i).unwrap_or_else(|| all[i].clone()))
        .collect()
}

fn repaired(rows: &[Item], protected: &HashSet<String>) -> HashSet<String> {
    let mut groups: HashMap<&str, Vec<&M>> = HashMap::new();
    for m in rows {
        if m.id.starts_with("local-") && m.role == "user" && m.timestamp > 0.0 && m.count() == 0 {
            let text = m.text.trim_matches(js_space);
            if !text.is_empty() && text != "图片" {
                groups.entry(text).or_default().push(m);
            }
        }
    }
    if groups.is_empty() {
        return HashSet::new();
    }
    let mut pairs = HashMap::new();
    for m in rows {
        if m.role != "user" || m.id.starts_with("local-") || m.timestamp <= 0.0 || m.count() != 0 {
            continue;
        }
        let Some(locals) = groups.get(m.text.trim_matches(js_space)) else {
            continue;
        };
        let hits: Vec<_> = locals
            .iter()
            .filter(|l| (-2.0..=180.0).contains(&(m.timestamp - l.timestamp)))
            .collect();
        for l in &hits {
            if matches!(l.delivery_state.as_str(), "" | "sent") && !protected.contains(&l.id) {
                pairs
                    .entry(l.id.clone())
                    .and_modify(|ok| *ok = false)
                    .or_insert(hits.len() == 1);
            }
        }
    }
    pairs
        .into_iter()
        .filter_map(|(s, ok)| ok.then_some(s))
        .collect()
}
#[derive(Default)]
pub(crate) struct Index<'a> {
    pub(crate) positions: Positions<'a>,
    others: HashMap<String, Vec<usize>>,
}
impl<'a> Index<'a> {
    pub(crate) fn find(&self, rows: &[Item], m: &M) -> Option<usize> {
        if let Some(&i) = self.positions.get(m.id.as_str()) {
            return Some(i);
        }
        for a in &m.aliases {
            if let Some(&i) = self.positions.get(a.as_str()) {
                if rows[i].id == *a {
                    return Some(i);
                }
            }
        }
        for a in &m.aliases {
            if let Some(&i) = self.positions.get(a.as_str()) {
                if equivalent(&rows[i], m) {
                    return Some(i);
                }
                for &j in self.others.get(a).into_iter().flatten() {
                    if equivalent(&rows[j], m) {
                        return Some(j);
                    }
                }
            }
        }
        None
    }
    pub(crate) fn remember(&mut self, m: &Item<'a>, i: usize) {
        let (id, aliases): (Cow<'a, str>, Vec<Cow<'a, str>>) = match m {
            Item::Borrowed(msg) => (
                Cow::Borrowed(&msg.id),
                msg.aliases
                    .iter()
                    .map(|s| Cow::Borrowed(s.as_str()))
                    .collect(),
            ),
            Item::Owned(msg) => (
                Cow::Owned(msg.id.clone()),
                msg.aliases.iter().cloned().map(Cow::Owned).collect(),
            ),
        };
        self.positions.insert(id, i);
        for a in aliases.into_iter().filter(|s| !s.is_empty()) {
            if *self.positions.entry(a.clone()).or_insert(i) != i {
                let other = self.others.entry(a.into_owned()).or_default();
                if !other.contains(&i) {
                    other.push(i);
                }
            }
        }
    }
}

pub fn merge<'a>(rows: &'a [M], page: &'a [M]) -> Vec<Item<'a>> {
    let mut out = dedup(rows, page, &HashSet::new());
    reorder(&mut out, page);
    out
}

pub(crate) fn dedup<'a>(
    rows: &'a [M],
    page: &'a [M],
    protected: &HashSet<String>,
) -> Vec<Item<'a>> {
    normalize(
        rows.iter().chain(page).map(Item::Borrowed).collect(),
        protected,
    )
}

pub(crate) fn normalize<'a>(rows: Vec<Item<'a>>, protected: &HashSet<String>) -> Vec<Item<'a>> {
    let input = visible(rows);
    let skip = repaired(&input, protected);
    let mut idx = Index::default();
    idx.positions.reserve(input.len());
    let mut out: Vec<Item> = Vec::with_capacity(input.len());
    let mut buckets: HashMap<_, Vec<usize>> = HashMap::new();
    let key = |m: &M| (m.turn_id.clone(), m.role.clone(), m.timestamp.to_bits());
    for m in &input {
        if m.role != "activity" && m.timestamp > 0.0 && legacy(&m.id) {
            buckets.insert(key(m), vec![]);
        }
    }
    for m in input {
        if skip.contains(&m.id)
            || (m.role == "user"
                && m.text
                    .trim_start_matches(js_space)
                    .starts_with("<external_codex_apps_open_page>"))
        {
            continue;
        }
        let mut bucket = if buckets.is_empty() {
            None
        } else {
            buckets.get_mut(&key(&m))
        };
        let slot = idx.find(&out, &m).or_else(|| {
            bucket
                .as_ref()?
                .iter()
                .copied()
                .find(|&j| equivalent(&out[j], &m))
        });
        let i = if let Some(i) = slot {
            let old = &out[i];
            let updated = resolve(old.clone(), m, Some((&out, i, &idx.positions)));
            if old.id.starts_with("local-") && old.id != updated.id {
                idx.positions.remove(old.id.as_str());
            }
            out[i] = updated;
            i
        } else {
            out.push(m);
            out.len() - 1
        };
        idx.remember(&out[i], i);
        if let Some(b) = bucket.take() {
            if !b.contains(&i) {
                b.push(i);
            }
        }
    }
    out
}

pub(crate) fn reorder(out: &mut [Item], page: &[M]) -> bool {
    let mut ids = HashMap::with_capacity(out.len());
    for (i, m) in out.iter().enumerate() {
        if !m.id.starts_with("local-") {
            ids.insert(&m.id, i);
        }
    }
    for (i, m) in out.iter().enumerate() {
        if !m.id.starts_with("local-") {
            for alias in &m.aliases {
                ids.entry(alias).or_insert(i);
            }
        }
    }
    let mut seen = vec![false; out.len()];
    let order: Vec<_> = page
        .iter()
        .filter_map(|m| ids.get(&m.id).copied())
        .filter(|&i| !std::mem::replace(&mut seen[i], true))
        .collect();
    if !order.is_sorted() {
        let moved: Vec<_> = order.iter().map(|&i| out[i].clone()).collect();
        let mut slots = order;
        slots.sort_unstable();
        for (slot, m) in slots.into_iter().zip(moved) {
            out[slot] = m;
        }
        return true;
    }
    false
}
