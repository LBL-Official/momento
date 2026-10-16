"""STRYKE advanced statistical intelligence: feature registry, point-in-time opportunity frames, estimators and the
24 feature families (usage, shot, possession, lineup/temporal) plus multiscale decayed rates, change-point detection,
feature discovery, the feature store and the MACHINE-facing contract. Every number here is computed from the
reconstructed play-by-play store under a Scope (season / competition / as-of cutoff / knowledge mode); nothing is
hard-coded. Provenance classes: observed | reconstructed | inferred | unavailable (see registry.FEATURES)."""
