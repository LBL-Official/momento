//! `momento-tape selftest-write`: a DETERMINISTIC tape (fixed incarnation/boot ids, step
//! clock, explicit stamps) used for byte-level conformance with the Python reference reader.
//! Three segments: a rotation inside incarnation 1, then a restart (incarnation 2).

use std::path::Path;

use serde_json::{Map, json};

use crate::tape::{
    Append, KIND_HTTP_RESP, KIND_QUALITY, KIND_REGISTRY, KIND_WS_CTL, KIND_WS_FRAME, STREAM_KALSHI,
    StepClock, TapeError, TapeWriter, WriterConfig, http_resp_payload_value, market_of_ws_frame,
};

pub const BASE_WALL_NS: i64 = 1_790_000_000_000_000_000;
pub const MIA: &str = "KXNBAGAME-26OCT06MIATOR-MIA";
pub const TOR: &str = "KXNBAGAME-26OCT06MIATOR-TOR";

pub fn frame(seq: u64, ticker: &str) -> Vec<u8> {
    json!({"type": "orderbook_delta", "sid": 1, "seq": seq,
           "msg": {"market_ticker": ticker, "price_dollars": "0.6000", "delta_fp": "1.00", "side": "yes"}})
    .to_string()
    .into_bytes()
}

fn cfg(inc: u8) -> WriterConfig {
    WriterConfig {
        rotate_ns: u64::MAX,
        rotate_bytes: u64::MAX,
        block_interval_ns: 0,
        checkpoint_every_records: u64::MAX,
        incarnation_id: Some([inc; 16]),
        boot_id: Some([0x22; 16]),
        ..WriterConfig::default()
    }
}

fn put_frame<C: crate::tape::Clock>(
    w: &mut TapeWriter<C>,
    seq: u64,
    ticker: &str,
    gen_: u32,
    i: &mut i64,
    off: i64,
) {
    *i += 1;
    let p = frame(seq, ticker);
    let m = market_of_ws_frame(&p);
    w.append_with(
        KIND_WS_FRAME,
        &p,
        Append {
            conn_gen: Some(gen_),
            stamp: Some((
                BASE_WALL_NS + off + *i * 1_000_000,
                5_000 + (*i as u64) * 1_000_000,
            )),
            market: m.as_deref(),
        },
    );
}

pub fn selftest_write(out: &Path) -> Result<(), TapeError> {
    let mut i = 0i64;
    {
        let mut w = TapeWriter::open(
            out,
            STREAM_KALSHI,
            cfg(0x11),
            StepClock::new(BASE_WALL_NS, 1_000, 1_000_000),
        )?;
        let g = w.new_connection();
        w.append_with(
            KIND_WS_CTL,
            json!({"ev": "connect", "conn_gen": g})
                .to_string()
                .as_bytes(),
            Append {
                conn_gen: Some(g),
                ..Default::default()
            },
        );
        for s in 1..=5 {
            put_frame(&mut w, s, MIA, g, &mut i, 0);
        }
        w.append(
            KIND_QUALITY,
            json!({"ev": "SEQ_GAP", "sid": 1, "expected": 6, "got": 8})
                .to_string()
                .as_bytes(),
        );
        for s in 8..=9 {
            put_frame(&mut w, s, TOR, g, &mut i, 0);
        }
        let mut extra = Map::new();
        extra.insert("queue_depth".into(), json!(0));
        w.checkpoint(extra);
        let meta = json!({"source": "kalshi_rest", "method": "GET", "url": "https://x/y", "status": 200,
                          "attempt": 1});
        w.append(
            KIND_HTTP_RESP,
            &http_resp_payload_value(&meta, br#"{"orderbook":{}}"#),
        );
        w.append(
            KIND_REGISTRY,
            json!({"registry_version": 1, "tickers": [MIA, TOR]})
                .to_string()
                .as_bytes(),
        );
        w.rotate()?;
        for s in 10..=12 {
            put_frame(&mut w, s, MIA, g, &mut i, 0);
        }
        w.close()?;
    }
    {
        // Restart: a new incarnation continues rec_idx, conn_gen and the chain.
        let mut w = TapeWriter::open(
            out,
            STREAM_KALSHI,
            cfg(0x33),
            StepClock::new(BASE_WALL_NS + 3_600_000_000_000, 500, 1_000_000),
        )?;
        let g = w.new_connection();
        w.append_with(
            KIND_WS_CTL,
            json!({"ev": "connect", "conn_gen": g})
                .to_string()
                .as_bytes(),
            Append {
                conn_gen: Some(g),
                ..Default::default()
            },
        );
        i = 3;
        for s in 1..=3 {
            put_frame(&mut w, s, TOR, g, &mut i, 3_600_000_000_000);
        }
        w.close()?;
    }
    Ok(())
}
