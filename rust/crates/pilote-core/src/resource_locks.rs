use std::collections::HashSet;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AccessMode {
    Read,
    Write,
}

#[derive(Default)]
pub struct ResourceLockTable {
    writers: HashSet<String>,
}

impl ResourceLockTable {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn try_acquire(&mut self, resource: &str, mode: AccessMode) -> bool {
        match mode {
            AccessMode::Read => !self.writers.contains(resource),
            AccessMode::Write => {
                if self.writers.contains(resource) {
                    false
                } else {
                    self.writers.insert(resource.to_string());
                    true
                }
            }
        }
    }

    pub fn release(&mut self, resource: &str) {
        self.writers.remove(resource);
    }
}

#[cfg(test)]
mod tests {
    use super::{AccessMode, ResourceLockTable};

    #[test]
    fn verrou_ecriture_exclusif() {
        let mut locks = ResourceLockTable::new();
        assert!(locks.try_acquire("notes.txt", AccessMode::Read));
        assert!(locks.try_acquire("notes.txt", AccessMode::Write));
        assert!(!locks.try_acquire("notes.txt", AccessMode::Write));
        assert!(!locks.try_acquire("notes.txt", AccessMode::Read));
        locks.release("notes.txt");
        assert!(locks.try_acquire("notes.txt", AccessMode::Read));
    }
}
