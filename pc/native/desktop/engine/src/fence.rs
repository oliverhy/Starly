//! Shutdown barrier. A count of zero and the closed bit transition in a
//! single CAS: no check-then-quit race with a newly accepted write.
use std::sync::{
    atomic::{AtomicUsize, Ordering},
    Arc,
};
const FROZEN: usize = usize::MAX;
#[derive(Default)]
pub struct WriteFence(Arc<AtomicUsize>);
pub struct WritePermit(Arc<AtomicUsize>);
impl WriteFence {
    pub fn acquire(&self) -> Option<WritePermit> {
        self.0
            .fetch_update(Ordering::AcqRel, Ordering::Acquire, |n| {
                n.checked_add(1).filter(|v| *v != FROZEN)
            })
            .ok()?;
        Some(WritePermit(self.0.clone()))
    }
    pub fn try_quiesce(&self) -> bool {
        self.0
            .compare_exchange(0, FROZEN, Ordering::AcqRel, Ordering::Acquire)
            .is_ok()
    }
    pub fn active(&self) -> bool {
        !matches!(self.0.load(Ordering::Acquire), 0 | FROZEN)
    }
    pub fn resume(&self) {
        let _ = self
            .0
            .compare_exchange(FROZEN, 0, Ordering::AcqRel, Ordering::Acquire);
    }
}
impl Drop for WritePermit {
    fn drop(&mut self) {
        self.0.fetch_sub(1, Ordering::AcqRel);
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn does_not_seal_active_writes_or_allow_new_ones_during_shutdown() {
        let f = WriteFence::default();
        let a = f.acquire().unwrap();
        let b = f.acquire().unwrap();
        assert!(!f.try_quiesce());
        drop(a);
        f.resume();
        assert!(!f.try_quiesce());
        drop(b);
        assert!(f.try_quiesce());
        assert!(f.acquire().is_none());
        f.resume();
        assert!(f.acquire().is_some());
    }
}
