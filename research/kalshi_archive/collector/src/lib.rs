//! Momento Kalshi tape collector. Market data only: no order code, no REST in this milestone.
#![forbid(unsafe_code)]

pub mod book;
pub mod core;
pub mod health;
pub mod protocol;
pub mod queue;
pub mod registry;
pub mod runtime;
pub mod selftest;
pub mod tape;
pub mod timeutil;
pub mod ws;
