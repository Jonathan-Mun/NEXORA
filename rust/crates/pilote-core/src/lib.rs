//! pilote-core : types partagés, verrous de ressources et futures briques de la Planning Loop.
pub mod contracts;
pub mod resource_locks;

pub use contracts::{ModelCallRecord, ResultEnvelope, TaskEnvelope, TaskPriority, TaskStatus};
pub use resource_locks::{AccessMode, ResourceLockTable};
