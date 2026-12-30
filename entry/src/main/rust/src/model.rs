//! Projection of an already parsed ArkTS message. Media and verbose command
//! details are opaque indices scoped to one batch, never paths, URIs or bytes.
use serde::{Deserialize, Serialize};
#[derive(Default, Clone, Debug, Deserialize, Serialize, PartialEq)]
#[serde(default, rename_all = "camelCase")]
pub struct Message {
    #[serde(skip_deserializing)]
    pub slot: usize,
    pub render_key: String,
    pub retained_media: bool,
    pub id: String,
    pub aliases: Vec<String>,
    pub role: String,
    pub phase: String,
    pub text: String,
    pub images: Vec<usize>,
    pub resources: Vec<usize>,
    pub activity_kind: String,
    pub activity_status: String,
    pub activity_detail: String,
    pub activity_detail_version: i64,
    pub image_count: i64,
    pub timestamp: f64,
    pub turn_id: String,
    pub turn_state: String,
    pub delivery_state: String,
}
impl Message {
    pub fn count(&self) -> i64 {
        self.image_count.max(self.images.len() as i64)
    }
}
