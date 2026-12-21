//! Boucle de planification multi-appels (Planning Loop).
//! Le modèle propose un plan structuré ; seul le moteur Rust change l'état.

#[derive(Debug, Clone)]
pub struct LoopLimits {
    pub max_calls: usize,
    pub max_depth: usize,
    pub max_parallel_tasks: usize,
}

impl Default for LoopLimits {
    fn default() -> Self {
        Self {
            max_calls: 5,
            max_depth: 3,
            max_parallel_tasks: 4,
        }
    }
}
