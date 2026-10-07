//! Tape v1 (`MKTAPE01`) writer, reader and verifier. Byte-compatible with
//! `research/kalshi_archive/python/momento_archive/tape.py` and `schemas/tape_v1.md`.
//!
//! Single writer per stream (flock on `.writer.lock`), append-only blocks (one zstd frame
//! with content checksum each), per-record CRC-32, SHA-256 hash chain across segments, SEAL
//! with a per-market index, `.mkt.open` -> `.mkt` atomic rename, torn-tail recovery.
//!
//! IO is retry-safe: `append` is purely in memory and never fails; `tick`/`flush`/`close`
//! return errors and can simply be called again (a partial block write is rolled back with
//! `set_len`, buffered records stay buffered).

use std::collections::BTreeMap;
use std::fmt;
use std::fs::{self, File, OpenOptions, TryLockError};
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};

use crate::timeutil;

pub const MAGIC: &[u8; 8] = b"MKTAPE01";
pub const VERSION: u16 = 1;
pub const HEADER_LEN: usize = 128;

pub const KIND_WS_FRAME: u8 = 1;
pub const KIND_WS_CTL: u8 = 2;
pub const KIND_HTTP_RESP: u8 = 3;
pub const KIND_QUALITY: u8 = 4;
pub const KIND_CHECKPOINT: u8 = 5;
pub const KIND_REGISTRY: u8 = 6;
pub const KIND_SEAL: u8 = 7;

pub const STREAM_KALSHI: u32 = 1;
pub const STREAM_ESPN: u32 = 2;
pub const STREAM_REST: u32 = 3;

/// Bytes of a record after `rec_len` that precede the payload.
pub const REC_FIXED: usize = 32;
pub const MAX_RECORD: usize = 16 * 1024 * 1024;
/// Sanity bound for a block's uncompressed size when reading (a block holds whole records).
pub const MAX_BLOCK_UNCOMP: usize = 64 * 1024 * 1024;
pub const ZSTD_LEVEL: i32 = 3;

pub type Chain = [u8; 32];
pub const ZERO_CHAIN: Chain = [0u8; 32];

pub fn kind_name(kind: u8) -> String {
    match kind {
        KIND_WS_FRAME => "WS_FRAME".into(),
        KIND_WS_CTL => "WS_CTL".into(),
        KIND_HTTP_RESP => "HTTP_RESP".into(),
        KIND_QUALITY => "QUALITY".into(),
        KIND_CHECKPOINT => "CHECKPOINT".into(),
        KIND_REGISTRY => "REGISTRY".into(),
        KIND_SEAL => "SEAL".into(),
        k => format!("UNKNOWN_{k}"),
    }
}

pub fn stream_dir_name(stream_kind: u32) -> &'static str {
    match stream_kind {
        STREAM_KALSHI => "kalshi",
        STREAM_ESPN => "espn",
        _ => "rest",
    }
}

#[derive(Debug)]
pub enum TapeError {
    Io(io::Error),
    /// Structurally invalid tape data.
    Corrupt(String),
    /// Another writer holds the stream.
    Locked(String),
}

impl fmt::Display for TapeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            TapeError::Io(e) => write!(f, "io: {e}"),
            TapeError::Corrupt(s) => write!(f, "corrupt tape: {s}"),
            TapeError::Locked(s) => write!(f, "{s}"),
        }
    }
}

impl std::error::Error for TapeError {}

impl From<io::Error> for TapeError {
    fn from(e: io::Error) -> Self {
        TapeError::Io(e)
    }
}

impl TapeError {
    /// True for ENOSPC / EDQUOT style failures.
    pub fn is_no_space(&self) -> bool {
        match self {
            TapeError::Io(e) => matches!(e.raw_os_error(), Some(28) | Some(69)),
            _ => false,
        }
    }
}

fn corrupt<T>(msg: impl Into<String>) -> Result<T, TapeError> {
    Err(TapeError::Corrupt(msg.into()))
}

// ---------------------------------------------------------------- clocks

/// Source of `(wall_ns, mono_ns)`. Injected so conformance output is deterministic.
pub trait Clock {
    fn now(&mut self) -> (i64, u64);
}

/// Real clocks: wall = CLOCK_REALTIME ns, mono = ns since this incarnation started.
#[derive(Clone, Copy, Debug)]
pub struct SystemClock {
    start: Instant,
}

impl SystemClock {
    pub fn new() -> Self {
        Self {
            start: Instant::now(),
        }
    }

    pub fn stamp(&self) -> (i64, u64) {
        let wall = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_nanos() as i64)
            .unwrap_or(0);
        (wall, self.start.elapsed().as_nanos() as u64)
    }
}

impl Default for SystemClock {
    fn default() -> Self {
        Self::new()
    }
}

impl Clock for SystemClock {
    fn now(&mut self) -> (i64, u64) {
        self.stamp()
    }
}

/// Deterministic clock: every call advances both counters by `step_ns`.
#[derive(Clone, Debug)]
pub struct StepClock {
    pub wall: i64,
    pub mono: u64,
    pub step_ns: i64,
}

impl StepClock {
    pub fn new(wall: i64, mono: u64, step_ns: i64) -> Self {
        Self {
            wall,
            mono,
            step_ns,
        }
    }
}

impl Clock for StepClock {
    fn now(&mut self) -> (i64, u64) {
        self.wall += self.step_ns;
        self.mono += self.step_ns as u64;
        (self.wall, self.mono)
    }
}

// ---------------------------------------------------------------- data types

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Header {
    pub stream_kind: u32,
    pub segment_seq: u64,
    pub first_rec_idx: u64,
    pub created_wall_ns: i64,
    pub created_mono_ns: u64,
    pub incarnation_id: [u8; 16],
    pub boot_id: [u8; 16],
    pub prev_chain: Chain,
    pub version: u16,
    pub flags: u32,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Record {
    pub kind: u8,
    pub conn_gen: u32,
    pub rec_idx: u64,
    pub wall_ns: i64,
    pub mono_ns: u64,
    pub payload: Vec<u8>,
    pub flags: u8,
}

impl Record {
    pub fn new(
        kind: u8,
        conn_gen: u32,
        rec_idx: u64,
        wall_ns: i64,
        mono_ns: u64,
        payload: Vec<u8>,
    ) -> Self {
        Self {
            kind,
            conn_gen,
            rec_idx,
            wall_ns,
            mono_ns,
            payload,
            flags: 0,
        }
    }

    pub fn kind_name(&self) -> String {
        kind_name(self.kind)
    }

    /// Bytes from `kind` through the end of the payload (the CRC and chain input).
    pub fn body(&self) -> Vec<u8> {
        let mut out = Vec::with_capacity(REC_FIXED + self.payload.len());
        write_body(
            &mut out,
            self.kind,
            self.flags,
            self.conn_gen,
            self.rec_idx,
            self.wall_ns,
            self.mono_ns,
            &self.payload,
        );
        out
    }

    pub fn json(&self) -> Result<Value, TapeError> {
        serde_json::from_slice(&self.payload)
            .map_err(|e| TapeError::Corrupt(format!("record json: {e}")))
    }
}

#[allow(clippy::too_many_arguments)]
fn write_body(
    out: &mut Vec<u8>,
    kind: u8,
    flags: u8,
    conn_gen: u32,
    rec_idx: u64,
    wall_ns: i64,
    mono_ns: u64,
    payload: &[u8],
) {
    out.push(kind);
    out.push(flags);
    out.extend_from_slice(&0u16.to_le_bytes());
    out.extend_from_slice(&conn_gen.to_le_bytes());
    out.extend_from_slice(&rec_idx.to_le_bytes());
    out.extend_from_slice(&wall_ns.to_le_bytes());
    out.extend_from_slice(&mono_ns.to_le_bytes());
    out.extend_from_slice(payload);
}

// ---------------------------------------------------------------- codecs

pub fn encode_header(h: &Header) -> [u8; HEADER_LEN] {
    let mut b = [0u8; HEADER_LEN];
    b[0..8].copy_from_slice(MAGIC);
    b[8..10].copy_from_slice(&h.version.to_le_bytes());
    b[10..12].copy_from_slice(&(HEADER_LEN as u16).to_le_bytes());
    b[12..16].copy_from_slice(&h.flags.to_le_bytes());
    b[16..20].copy_from_slice(&h.stream_kind.to_le_bytes());
    // 20..24 reserved
    b[24..32].copy_from_slice(&h.segment_seq.to_le_bytes());
    b[32..40].copy_from_slice(&h.first_rec_idx.to_le_bytes());
    b[40..48].copy_from_slice(&h.created_wall_ns.to_le_bytes());
    b[48..56].copy_from_slice(&h.created_mono_ns.to_le_bytes());
    b[56..72].copy_from_slice(&h.incarnation_id);
    b[72..88].copy_from_slice(&h.boot_id);
    b[88..120].copy_from_slice(&h.prev_chain);
    // 120..128 reserved
    b
}

fn u16_at(b: &[u8], o: usize) -> u16 {
    u16::from_le_bytes([b[o], b[o + 1]])
}
fn u32_at(b: &[u8], o: usize) -> u32 {
    u32::from_le_bytes(b[o..o + 4].try_into().expect("4 bytes"))
}
fn u64_at(b: &[u8], o: usize) -> u64 {
    u64::from_le_bytes(b[o..o + 8].try_into().expect("8 bytes"))
}
fn i64_at(b: &[u8], o: usize) -> i64 {
    i64::from_le_bytes(b[o..o + 8].try_into().expect("8 bytes"))
}

pub fn parse_header(b: &[u8]) -> Result<Header, TapeError> {
    if b.len() < HEADER_LEN {
        return corrupt("short header");
    }
    if &b[0..8] != MAGIC {
        return corrupt("bad magic");
    }
    let version = u16_at(b, 8);
    let hlen = u16_at(b, 10);
    if version != VERSION || hlen as usize != HEADER_LEN {
        return corrupt(format!("unsupported version {version}/{hlen}"));
    }
    Ok(Header {
        version,
        flags: u32_at(b, 12),
        stream_kind: u32_at(b, 16),
        segment_seq: u64_at(b, 24),
        first_rec_idx: u64_at(b, 32),
        created_wall_ns: i64_at(b, 40),
        created_mono_ns: u64_at(b, 48),
        incarnation_id: b[56..72].try_into().expect("16"),
        boot_id: b[72..88].try_into().expect("16"),
        prev_chain: b[88..120].try_into().expect("32"),
    })
}

/// Append one encoded record (`rec_len`, body, crc32) to `out`; returns the body range.
#[allow(clippy::too_many_arguments)]
pub fn encode_record_into(
    out: &mut Vec<u8>,
    kind: u8,
    conn_gen: u32,
    rec_idx: u64,
    wall_ns: i64,
    mono_ns: u64,
    payload: &[u8],
) -> std::ops::Range<usize> {
    let rec_len = (REC_FIXED + payload.len() + 4) as u32;
    out.extend_from_slice(&rec_len.to_le_bytes());
    let body_start = out.len();
    write_body(out, kind, 0, conn_gen, rec_idx, wall_ns, mono_ns, payload);
    let body_end = out.len();
    let crc = crc32fast::hash(&out[body_start..body_end]);
    out.extend_from_slice(&crc.to_le_bytes());
    body_start..body_end
}

pub fn encode_record(rec: &Record) -> Vec<u8> {
    let mut out = Vec::with_capacity(8 + REC_FIXED + rec.payload.len());
    encode_record_into(
        &mut out,
        rec.kind,
        rec.conn_gen,
        rec.rec_idx,
        rec.wall_ns,
        rec.mono_ns,
        &rec.payload,
    );
    out
}

/// Parse the decompressed content of one block. Any defect is an error.
pub fn parse_records(buf: &[u8]) -> Result<Vec<Record>, TapeError> {
    let mut out = Vec::new();
    let mut pos = 0usize;
    let end = buf.len();
    while pos < end {
        if end - pos < 4 {
            return corrupt("truncated rec_len");
        }
        let rec_len = u32_at(buf, pos) as usize;
        if !(REC_FIXED + 4..=MAX_RECORD + REC_FIXED + 4).contains(&rec_len) {
            return corrupt(format!("bad rec_len {rec_len}"));
        }
        if pos + 4 + rec_len > end {
            return corrupt("record spans block end");
        }
        let body_start = pos + 4;
        let body_end = pos + 4 + rec_len - 4;
        let crc = u32_at(buf, body_end);
        let body = &buf[body_start..body_end];
        if crc32fast::hash(body) != crc {
            return corrupt("record crc mismatch");
        }
        out.push(Record {
            kind: body[0],
            flags: body[1],
            conn_gen: u32_at(body, 4),
            rec_idx: u64_at(body, 8),
            wall_ns: i64_at(body, 16),
            mono_ns: u64_at(body, 24),
            payload: body[REC_FIXED..].to_vec(),
        });
        pos = body_end + 4;
    }
    Ok(out)
}

pub fn new_compressor() -> io::Result<zstd::bulk::Compressor<'static>> {
    let mut c = zstd::bulk::Compressor::new(ZSTD_LEVEL)?;
    c.set_parameter(zstd::zstd_safe::CParameter::ChecksumFlag(true))?;
    Ok(c)
}

/// `u32 comp_len | u32 uncomp_len | zstd frame (content checksum on)`.
pub fn compress_block(c: &mut zstd::bulk::Compressor<'_>, content: &[u8]) -> io::Result<Vec<u8>> {
    let comp = c.compress(content)?;
    let mut out = Vec::with_capacity(8 + comp.len());
    out.extend_from_slice(&(comp.len() as u32).to_le_bytes());
    out.extend_from_slice(&(content.len() as u32).to_le_bytes());
    out.extend_from_slice(&comp);
    Ok(out)
}

fn decode_block(comp: &[u8], uncomp_len: usize) -> Result<Vec<Record>, TapeError> {
    if uncomp_len > MAX_BLOCK_UNCOMP {
        return corrupt("uncomp_len too large");
    }
    let content = zstd::bulk::decompress(comp, uncomp_len)
        .map_err(|e| TapeError::Corrupt(format!("zstd: {e}")))?;
    if content.len() != uncomp_len {
        return corrupt("uncomp_len mismatch");
    }
    parse_records(&content)
}

pub fn chain_step(chain: &Chain, body: &[u8]) -> Chain {
    let mut h = Sha256::new();
    h.update(chain);
    h.update(body);
    h.finalize().into()
}

pub fn chain_step_record(chain: &Chain, rec: &Record) -> Chain {
    chain_step(chain, &rec.body())
}

pub fn hex(b: &[u8]) -> String {
    let mut s = String::with_capacity(b.len() * 2);
    for x in b {
        s.push_str(&format!("{x:02x}"));
    }
    s
}

pub fn from_hex32(s: &str) -> Option<Chain> {
    if s.len() != 64 {
        return None;
    }
    let mut out = [0u8; 32];
    for (i, o) in out.iter_mut().enumerate() {
        *o = u8::from_str_radix(s.get(i * 2..i * 2 + 2)?, 16).ok()?;
    }
    Some(out)
}

/// `u32 meta_len` + meta JSON + raw body. `meta_json` is already-serialized JSON.
pub fn http_resp_payload(meta_json: &str, body: &[u8]) -> Vec<u8> {
    let m = meta_json.as_bytes();
    let mut out = Vec::with_capacity(4 + m.len() + body.len());
    out.extend_from_slice(&(m.len() as u32).to_le_bytes());
    out.extend_from_slice(m);
    out.extend_from_slice(body);
    out
}

/// Like [`http_resp_payload`] but serializes `meta` (keys sorted, compact).
pub fn http_resp_payload_value(meta: &Value, body: &[u8]) -> Vec<u8> {
    http_resp_payload(&meta.to_string(), body)
}

pub fn parse_http_resp(payload: &[u8]) -> Result<(Value, &[u8]), TapeError> {
    if payload.len() < 4 {
        return corrupt("short http payload");
    }
    let n = u32_at(payload, 0) as usize;
    if payload.len() < 4 + n {
        return corrupt("http meta overruns payload");
    }
    let meta = serde_json::from_slice(&payload[4..4 + n])
        .map_err(|e| TapeError::Corrupt(format!("http meta: {e}")))?;
    Ok((meta, &payload[4 + n..]))
}

/// Best-effort market ticker of a Kalshi WS frame (`msg.market_ticker`, else `msg.ticker`).
pub fn market_of_ws_frame(payload: &[u8]) -> Option<String> {
    let v: Value = serde_json::from_slice(payload).ok()?;
    market_of_value(&v)
}

pub fn market_of_value(v: &Value) -> Option<String> {
    let msg = v.get("msg")?.as_object()?;
    let pick = |k: &str| msg.get(k).and_then(Value::as_str).filter(|s| !s.is_empty());
    pick("market_ticker")
        .or_else(|| pick("ticker"))
        .map(str::to_string)
}

// ---------------------------------------------------------------- reading

#[derive(Debug)]
pub struct SegmentRead {
    pub path: PathBuf,
    pub header: Header,
    pub records: Vec<Record>,
    pub sealed: bool,
    /// Byte offset after the last fully valid block.
    pub valid_bytes: u64,
    /// Trailing bytes after `valid_bytes` that do not decode.
    pub torn_tail: bool,
    /// Chain after the last non-SEAL record.
    pub chain_end: Chain,
    pub errors: Vec<String>,
}

impl SegmentRead {
    pub fn seal(&self) -> Option<Value> {
        match self.records.last() {
            Some(r) if r.kind == KIND_SEAL => r.json().ok(),
            _ => None,
        }
    }
}

/// Read a segment, tolerating (and reporting) a torn final block. A corrupt non-final block
/// is an error.
pub fn read_segment(path: &Path) -> Result<SegmentRead, TapeError> {
    let mut data = Vec::new();
    File::open(path)?.read_to_end(&mut data)?;
    read_segment_bytes(path, &data)
}

pub fn read_segment_bytes(path: &Path, data: &[u8]) -> Result<SegmentRead, TapeError> {
    let header = parse_header(data)?;
    let mut pos = HEADER_LEN;
    let mut records = Vec::new();
    let mut errors = Vec::new();
    let mut torn = false;
    let mut valid = HEADER_LEN;
    while pos < data.len() {
        if data.len() - pos < 8 {
            torn = true;
            break;
        }
        let comp_len = u32_at(data, pos) as usize;
        let uncomp_len = u32_at(data, pos + 4) as usize;
        if pos + 8 + comp_len > data.len() {
            torn = true;
            break;
        }
        let comp = &data[pos + 8..pos + 8 + comp_len];
        match decode_block(comp, uncomp_len) {
            Ok(recs) => records.extend(recs),
            Err(e) => {
                if pos + 8 + comp_len == data.len() {
                    torn = true;
                    errors.push(format!("final block undecodable: {e}"));
                    break;
                }
                return corrupt(format!(
                    "corrupt block at byte {pos} of {}: {e}",
                    path.file_name()
                        .map(|n| n.to_string_lossy())
                        .unwrap_or_default()
                ));
            }
        }
        pos += 8 + comp_len;
        valid = pos;
    }
    let mut chain = header.prev_chain;
    for r in &records {
        if r.kind != KIND_SEAL {
            chain = chain_step_record(&chain, r);
        }
    }
    let sealed = records.last().is_some_and(|r| r.kind == KIND_SEAL);
    Ok(SegmentRead {
        path: path.to_path_buf(),
        header,
        records,
        sealed,
        valid_bytes: valid as u64,
        torn_tail: torn,
        chain_end: chain,
        errors,
    })
}

#[derive(Debug, Clone)]
pub struct VerifyReport {
    pub path: String,
    pub ok: bool,
    pub sealed: bool,
    pub n_records: usize,
    pub errors: Vec<String>,
    pub chain_end_hex: String,
}

pub fn verify_segment(path: &Path, prev_chain: Option<&Chain>) -> VerifyReport {
    let seg = match read_segment(path) {
        Ok(s) => s,
        Err(e) => {
            return VerifyReport {
                path: path.display().to_string(),
                ok: false,
                sealed: false,
                n_records: 0,
                errors: vec![e.to_string()],
                chain_end_hex: String::new(),
            };
        }
    };
    let mut errors = seg.errors.clone();
    if seg.torn_tail {
        errors.push("torn tail".into());
    }
    if let Some(p) = prev_chain
        && &seg.header.prev_chain != p
    {
        errors.push("prev_chain does not match previous segment seal".into());
    }
    let mut expect = seg.header.first_rec_idx;
    let mut chain = seg.header.prev_chain;
    for rec in &seg.records {
        if rec.rec_idx != expect {
            errors.push(format!(
                "rec_idx hole: expected {expect} got {}",
                rec.rec_idx
            ));
            expect = rec.rec_idx;
        }
        expect += 1;
        if rec.kind == KIND_SEAL {
            continue;
        }
        if rec.kind == KIND_CHECKPOINT {
            match rec.json() {
                Ok(v) => {
                    if let Some(claimed) = v.get("chain").and_then(Value::as_str)
                        && claimed != hex(&chain)
                    {
                        errors.push(format!(
                            "checkpoint chain mismatch at rec_idx {}",
                            rec.rec_idx
                        ));
                    }
                }
                Err(e) => errors.push(format!("checkpoint json at rec_idx {}: {e}", rec.rec_idx)),
            }
        }
        chain = chain_step_record(&chain, rec);
    }
    if seg.sealed
        && let Some(seal) = seg.seal()
    {
        let non_seal: Vec<&Record> = seg.records.iter().filter(|r| r.kind != KIND_SEAL).collect();
        if seal.get("chain").and_then(Value::as_str) != Some(hex(&chain).as_str()) {
            errors.push("seal chain mismatch".into());
        }
        if seal.get("n_records").and_then(Value::as_u64) != Some(non_seal.len() as u64) {
            errors.push("seal n_records mismatch".into());
        }
        if let (Some(first), Some(last)) = (non_seal.first(), non_seal.last())
            && (seal.get("first_rec_idx").and_then(Value::as_u64) != Some(first.rec_idx)
                || seal.get("last_rec_idx").and_then(Value::as_u64) != Some(last.rec_idx))
        {
            errors.push("seal rec_idx range mismatch".into());
        }
    }
    if path.to_string_lossy().ends_with(".mkt") && !seg.sealed {
        errors.push("sealed filename without SEAL record".into());
    }
    VerifyReport {
        path: path.display().to_string(),
        ok: errors.is_empty(),
        sealed: seg.sealed,
        n_records: seg.records.len(),
        errors,
        chain_end_hex: hex(&chain),
    }
}

fn parse_seg_name(name: &str) -> Option<(u64, bool)> {
    let rest = name.strip_prefix("seg_")?;
    let digits: String = rest.chars().take_while(char::is_ascii_digit).collect();
    if digits.len() != 8 {
        return None;
    }
    let tail = &rest[8..];
    let seq: u64 = digits.parse().ok()?;
    match tail {
        ".mkt" => Some((seq, false)),
        ".mkt.open" => Some((seq, true)),
        _ => None,
    }
}

/// Segment files below `<stream_dir>/<day>/`, ordered by segment sequence.
pub fn list_segments(stream_dir: &Path, include_open: bool) -> Vec<PathBuf> {
    let mut found: Vec<(u64, PathBuf)> = Vec::new();
    let Ok(days) = fs::read_dir(stream_dir) else {
        return Vec::new();
    };
    for day in days.flatten() {
        if !day.path().is_dir() {
            continue;
        }
        let Ok(files) = fs::read_dir(day.path()) else {
            continue;
        };
        for f in files.flatten() {
            let name = f.file_name().to_string_lossy().to_string();
            if let Some((seq, open)) = parse_seg_name(&name)
                && (include_open || !open)
            {
                found.push((seq, f.path()));
            }
        }
    }
    found.sort();
    found.into_iter().map(|(_, p)| p).collect()
}

/// Highest segment sequence among every file that looks like a segment (including
/// `.corrupt` leftovers) so a new segment never reuses a name.
fn max_seq_on_disk(stream_dir: &Path) -> u64 {
    let mut max = 0u64;
    let Ok(days) = fs::read_dir(stream_dir) else {
        return 0;
    };
    for day in days.flatten() {
        let Ok(files) = fs::read_dir(day.path()) else {
            continue;
        };
        for f in files.flatten() {
            let name = f.file_name().to_string_lossy().to_string();
            if let Some(rest) = name.strip_prefix("seg_") {
                let digits: String = rest.chars().take_while(char::is_ascii_digit).collect();
                if let Ok(n) = digits.parse::<u64>() {
                    max = max.max(n);
                }
            }
        }
    }
    max
}

/// Verify every sealed segment and the cross-segment chain and rec_idx continuity.
pub fn verify_stream(stream_dir: &Path) -> Vec<VerifyReport> {
    let mut reports = Vec::new();
    let mut prev_chain: Option<Chain> = None;
    let mut prev_last: Option<u64> = None;
    for p in list_segments(stream_dir, false) {
        let mut rep = verify_segment(&p, prev_chain.as_ref());
        let seg = read_segment(&p).ok();
        if rep.ok
            && let (Some(pl), Some(seg)) = (prev_last, seg.as_ref())
            && seg.header.first_rec_idx != pl + 1
        {
            rep.ok = false;
            rep.errors
                .push("rec_idx discontinuity between segments".into());
        }
        if !rep.chain_end_hex.is_empty() {
            prev_chain = from_hex32(&rep.chain_end_hex);
            if let Some(seg) = seg.as_ref() {
                prev_last = seg.records.last().map(|r| r.rec_idx).or(prev_last);
            }
        }
        reports.push(rep);
    }
    reports
}

/// All records of the given segments in order, with their segment header.
pub fn read_all_records(paths: &[PathBuf]) -> Result<Vec<(Header, Record)>, TapeError> {
    let mut out = Vec::new();
    for p in paths {
        let seg = read_segment(p)?;
        for r in seg.records {
            out.push((seg.header.clone(), r));
        }
    }
    Ok(out)
}

// ---------------------------------------------------------------- writer

#[derive(Clone, Debug)]
pub struct WriterConfig {
    pub rotate_ns: u64,
    pub rotate_bytes: u64,
    pub block_interval_ns: u64,
    pub block_max_bytes: usize,
    pub fsync_interval_ns: u64,
    pub checkpoint_every_records: u64,
    pub incarnation_id: Option<[u8; 16]>,
    pub boot_id: Option<[u8; 16]>,
    /// How long `open` keeps retrying the single-writer lock before giving up. A short grace
    /// period covers a predecessor that is still exiting (flock is released only once every
    /// duplicate of the descriptor, including one briefly held by a forking child, is closed).
    pub lock_wait_ns: u64,
}

impl Default for WriterConfig {
    fn default() -> Self {
        Self {
            rotate_ns: 900 * 1_000_000_000,
            rotate_bytes: 64 * 1024 * 1024,
            block_interval_ns: 250_000_000,
            block_max_bytes: 256 * 1024,
            fsync_interval_ns: 1_000_000_000,
            checkpoint_every_records: 5000,
            incarnation_id: None,
            boot_id: None,
            lock_wait_ns: 500_000_000,
        }
    }
}

/// Optional per-record overrides for [`TapeWriter::append_with`].
#[derive(Default)]
pub struct Append<'a> {
    pub conn_gen: Option<u32>,
    pub stamp: Option<(i64, u64)>,
    /// Market ticker for the seal index (WS_FRAME only).
    pub market: Option<&'a str>,
}

struct Seg {
    seq: u64,
    day: String,
    open_path: PathBuf,
    file: Option<File>,
    file_len: u64,
    started_mono: u64,
    first_idx: u64,
    nrec: u64,
    start_chain: Chain,
    created_wall: i64,
    created_mono: u64,
    market_index: BTreeMap<String, (u64, u64, u64)>,
    seal_queued: bool,
    dirty: bool,
}

pub struct TapeWriter<C: Clock> {
    stream_kind: u32,
    stream_dir: PathBuf,
    cfg: WriterConfig,
    clock: C,
    _lock: File,
    incarnation_id: [u8; 16],
    boot_id: [u8; 16],
    chain: Chain,
    next_idx: u64,
    next_seq: u64,
    conn_gen: u32,
    buf: Vec<u8>,
    cur: Option<Seg>,
    last_block: u64,
    last_fsync: u64,
    since_checkpoint: u64,
    closed: bool,
    comp: zstd::bulk::Compressor<'static>,
    /// Compressed bytes written to disk by this incarnation (headers included).
    pub bytes_written_total: u64,
    pub records_total: u64,
    recovery_notes: Vec<Value>,
}

impl<C: Clock> TapeWriter<C> {
    /// Open (and recover) the stream under `root/tape/<stream>/`. Fails with
    /// [`TapeError::Locked`] when another writer holds the stream.
    pub fn open(
        root: &Path,
        stream_kind: u32,
        cfg: WriterConfig,
        mut clock: C,
    ) -> Result<Self, TapeError> {
        let stream_dir = root.join("tape").join(stream_dir_name(stream_kind));
        fs::create_dir_all(&stream_dir)?;
        let lock = OpenOptions::new()
            .create(true)
            .truncate(false)
            .write(true)
            .open(stream_dir.join(".writer.lock"))?;
        let wait_until = Instant::now() + std::time::Duration::from_nanos(cfg.lock_wait_ns);
        loop {
            match lock.try_lock() {
                Ok(()) => break,
                Err(TryLockError::WouldBlock) => {
                    if Instant::now() >= wait_until {
                        return Err(TapeError::Locked(format!(
                            "another writer holds {}",
                            stream_dir.display()
                        )));
                    }
                    std::thread::sleep(std::time::Duration::from_millis(20));
                }
                Err(TryLockError::Error(e)) => return Err(TapeError::Io(e)),
            }
        }
        let incarnation_id = cfg.incarnation_id.unwrap_or_else(random_16);
        let boot_id = cfg.boot_id.unwrap_or_else(boot_id_bytes);
        let (_, mono0) = clock.now();
        let mut w = Self {
            stream_kind,
            stream_dir,
            cfg,
            clock,
            _lock: lock,
            incarnation_id,
            boot_id,
            chain: ZERO_CHAIN,
            next_idx: 0,
            next_seq: 1,
            conn_gen: 0,
            buf: Vec::new(),
            cur: None,
            last_block: mono0,
            last_fsync: mono0,
            since_checkpoint: 0,
            closed: false,
            comp: new_compressor()?,
            bytes_written_total: 0,
            records_total: 0,
            recovery_notes: Vec::new(),
        };
        w.recover()?;
        Ok(w)
    }

    // -- accessors
    pub fn conn_gen(&self) -> u32 {
        self.conn_gen
    }
    pub fn incarnation_id(&self) -> [u8; 16] {
        self.incarnation_id
    }
    pub fn stream_dir(&self) -> &Path {
        &self.stream_dir
    }
    pub fn next_rec_idx(&self) -> u64 {
        self.next_idx
    }
    /// Sequence of the open (or about to open) segment.
    pub fn segment_seq(&self) -> u64 {
        self.cur.as_ref().map(|s| s.seq).unwrap_or(self.next_seq)
    }
    pub fn buffered_bytes(&self) -> usize {
        self.buf.len()
    }
    pub fn chain(&self) -> Chain {
        self.chain
    }
    pub fn clock_now(&mut self) -> (i64, u64) {
        self.clock.now()
    }

    /// Start a new connection generation (Python `new_connection`).
    pub fn new_connection(&mut self) -> u32 {
        self.conn_gen += 1;
        self.conn_gen
    }

    // -- recovery
    fn recover(&mut self) -> Result<(), TapeError> {
        let sealed = list_segments(&self.stream_dir, false);
        let opens: Vec<PathBuf> = list_segments(&self.stream_dir, true)
            .into_iter()
            .filter(|p| p.to_string_lossy().ends_with(".mkt.open"))
            .collect();
        self.next_seq = max_seq_on_disk(&self.stream_dir) + 1;
        let had_prior = !sealed.is_empty() || !opens.is_empty();
        // State continues from the newest readable sealed segment.
        for p in sealed.iter().rev() {
            match read_segment(p) {
                Ok(last) => {
                    self.chain = last.chain_end;
                    self.next_idx = last
                        .records
                        .last()
                        .map(|r| r.rec_idx + 1)
                        .unwrap_or(last.header.first_rec_idx);
                    self.conn_gen = last.records.iter().map(|r| r.conn_gen).max().unwrap_or(0);
                    break;
                }
                Err(e) => self.recovery_notes.push(json!({
                    "ev": "SEGMENT_UNREADABLE",
                    "file": p.file_name().map(|n| n.to_string_lossy().to_string()),
                    "error": e.to_string(),
                })),
            }
        }
        for p in &opens {
            self.recover_open(p)?;
        }
        if had_prior {
            let notes = std::mem::take(&mut self.recovery_notes);
            for n in notes {
                self.append(KIND_QUALITY, n.to_string().as_bytes());
            }
            let inc = hex(&self.incarnation_id);
            self.append(
                KIND_QUALITY,
                json!({"ev": "PROCESS_RESTART", "incarnation_id": inc})
                    .to_string()
                    .as_bytes(),
            );
        }
        Ok(())
    }

    fn recover_open(&mut self, path: &Path) -> Result<(), TapeError> {
        let name = path
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_default();
        let seg = match read_segment(path) {
            Ok(s) => s,
            Err(e) => {
                // Header or a middle block is unreadable: keep the file for inspection.
                fs::rename(path, path.with_extension("open.corrupt"))?;
                self.recovery_notes.push(json!({
                    "ev": "SEGMENT_UNREADABLE", "file": name, "error": e.to_string(),
                }));
                return Ok(());
            }
        };
        let (wall, mono) = self.clock.now();
        let mut idx = seg
            .records
            .last()
            .map(|r| r.rec_idx + 1)
            .unwrap_or(seg.header.first_rec_idx);
        let mut chain = seg.chain_end;
        let final_path = path.with_extension("");
        if seg.sealed {
            fs::rename(path, &final_path)?;
            fsync_dir(path.parent().unwrap_or(Path::new(".")))?;
            self.after_recover(&seg, chain, idx);
            return Ok(());
        }
        let mut extra: Vec<Record> = Vec::new();
        let mut file = OpenOptions::new().read(true).write(true).open(path)?;
        if seg.torn_tail {
            let total = file.metadata()?.len();
            file.set_len(seg.valid_bytes)?;
            extra.push(Record::new(
                KIND_QUALITY,
                0,
                idx,
                wall,
                mono,
                json!({"ev": "TORN_TAIL_TRUNCATED", "bytes_dropped": total - seg.valid_bytes, "file": name})
                    .to_string()
                    .into_bytes(),
            ));
            idx += 1;
        }
        extra.push(Record::new(
            KIND_QUALITY,
            0,
            idx,
            wall,
            mono,
            json!({"ev": "UNSEALED_RECOVERED", "file": name})
                .to_string()
                .into_bytes(),
        ));
        idx += 1;
        for r in &extra {
            chain = chain_step_record(&chain, r);
        }
        let mut non_seal: Vec<&Record> =
            seg.records.iter().filter(|r| r.kind != KIND_SEAL).collect();
        non_seal.extend(extra.iter());
        let seal_payload = seal_dict(&chain, &non_seal);
        let seal = Record::new(
            KIND_SEAL,
            0,
            idx,
            wall,
            mono,
            seal_payload.to_string().into_bytes(),
        );
        idx += 1;
        let mut content = Vec::new();
        for r in extra.iter().chain(std::iter::once(&seal)) {
            content.extend_from_slice(&encode_record(r));
        }
        let block = compress_block(&mut self.comp, &content)?;
        file.seek(SeekFrom::End(0))?;
        file.write_all(&block)?;
        file.sync_all()?;
        drop(file);
        fs::rename(path, &final_path)?;
        fsync_dir(path.parent().unwrap_or(Path::new(".")))?;
        self.after_recover(&seg, chain, idx);
        Ok(())
    }

    fn after_recover(&mut self, seg: &SegmentRead, chain: Chain, next_idx: u64) {
        self.chain = chain;
        self.next_idx = next_idx;
        self.next_seq = self.next_seq.max(seg.header.segment_seq + 1);
        let g = seg.records.iter().map(|r| r.conn_gen).max().unwrap_or(0);
        self.conn_gen = self.conn_gen.max(g);
    }

    // -- append path (in memory only)
    pub fn append(&mut self, kind: u8, payload: &[u8]) -> u64 {
        self.append_with(kind, payload, Append::default())
    }

    pub fn append_with(&mut self, kind: u8, payload: &[u8], a: Append<'_>) -> u64 {
        debug_assert!(!self.closed, "append after close");
        if self.cur.is_none() {
            self.begin_segment();
        }
        let (wall, mono) = match a.stamp {
            Some(s) => s,
            None => self.clock.now(),
        };
        let conn_gen = match a.conn_gen {
            Some(g) => {
                self.conn_gen = self.conn_gen.max(g);
                g
            }
            None => self.conn_gen,
        };
        let idx = self.next_idx;
        self.next_idx += 1;
        let range = encode_record_into(&mut self.buf, kind, conn_gen, idx, wall, mono, payload);
        self.chain = chain_step(&self.chain, &self.buf[range]);
        self.records_total += 1;
        self.since_checkpoint += 1;
        let seg = self.cur.as_mut().expect("segment begun");
        seg.nrec += 1;
        if kind == KIND_WS_FRAME
            && let Some(m) = a.market
            && !m.is_empty()
        {
            let e = seg
                .market_index
                .entry(m.to_string())
                .or_insert((0, idx, idx));
            e.0 += 1;
            e.2 = idx;
        }
        if self.since_checkpoint >= self.cfg.checkpoint_every_records && kind != KIND_CHECKPOINT {
            self.checkpoint(Map::new());
        }
        idx
    }

    /// Append a CHECKPOINT carrying the chain value over every record before it.
    pub fn checkpoint(&mut self, extra: Map<String, Value>) {
        if self.cur.is_none() {
            self.begin_segment();
        }
        let seg = self.cur.as_ref().expect("segment begun");
        let mut body = extra;
        body.insert("chain".into(), Value::String(hex(&self.chain)));
        body.insert("n_records".into(), json!(seg.nrec));
        body.insert("seg".into(), json!(seg.seq));
        self.since_checkpoint = 0;
        let payload = Value::Object(body).to_string();
        self.append(KIND_CHECKPOINT, payload.as_bytes());
    }

    fn begin_segment(&mut self) {
        let (wall, mono) = self.clock.now();
        let seq = self.next_seq;
        self.next_seq += 1;
        let day = timeutil::utc_day(wall);
        let open_path = self
            .stream_dir
            .join(&day)
            .join(format!("seg_{seq:08}.mkt.open"));
        self.cur = Some(Seg {
            seq,
            day,
            open_path,
            file: None,
            file_len: 0,
            started_mono: mono,
            first_idx: self.next_idx,
            nrec: 0,
            start_chain: self.chain,
            created_wall: wall,
            created_mono: mono,
            market_index: BTreeMap::new(),
            seal_queued: false,
            dirty: false,
        });
        self.last_block = mono;
        self.last_fsync = mono;
    }

    // -- scheduling
    /// Write a block / fsync / rotate when due. Safe to call repeatedly; on error call again.
    pub fn tick(&mut self, force: bool) -> Result<(), TapeError> {
        let (wall, mono) = self.clock.now();
        if self.cur.is_none() {
            return Ok(());
        }
        if !self.buf.is_empty()
            && (force
                || mono.saturating_sub(self.last_block) >= self.cfg.block_interval_ns
                || self.buf.len() >= self.cfg.block_max_bytes)
        {
            self.write_block(mono)?;
        }
        if let Some(seg) = self.cur.as_ref()
            && seg.dirty
            && (force || mono.saturating_sub(self.last_fsync) >= self.cfg.fsync_interval_ns)
        {
            self.fsync(mono)?;
        }
        if self.should_rotate(wall, mono) {
            self.rotate()?;
        }
        Ok(())
    }

    /// Write and fsync everything buffered.
    pub fn flush(&mut self) -> Result<(), TapeError> {
        self.tick(true)
    }

    fn should_rotate(&self, wall: i64, mono: u64) -> bool {
        let Some(seg) = self.cur.as_ref() else {
            return false;
        };
        mono.saturating_sub(seg.started_mono) >= self.cfg.rotate_ns
            || seg.file_len >= self.cfg.rotate_bytes
            || timeutil::utc_day(wall) != seg.day
    }

    fn ensure_file(&mut self) -> Result<(), TapeError> {
        let (inc, boot, kind) = (self.incarnation_id, self.boot_id, self.stream_kind);
        let seg = self.cur.as_mut().expect("segment begun");
        if seg.file.is_some() {
            return Ok(());
        }
        let dir = seg.open_path.parent().expect("segment dir").to_path_buf();
        fs::create_dir_all(&dir)?;
        let mut f = OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(true)
            .open(&seg.open_path)?;
        let header = Header {
            stream_kind: kind,
            segment_seq: seg.seq,
            first_rec_idx: seg.first_idx,
            created_wall_ns: seg.created_wall,
            created_mono_ns: seg.created_mono,
            incarnation_id: inc,
            boot_id: boot,
            prev_chain: seg.start_chain,
            version: VERSION,
            flags: 0,
        };
        f.write_all(&encode_header(&header))?;
        f.sync_all()?;
        fsync_dir(&dir)?;
        seg.file_len = HEADER_LEN as u64;
        seg.file = Some(f);
        self.bytes_written_total += HEADER_LEN as u64;
        Ok(())
    }

    fn write_block(&mut self, mono: u64) -> Result<(), TapeError> {
        if self.buf.is_empty() {
            return Ok(());
        }
        self.ensure_file()?;
        let data = compress_block(&mut self.comp, &self.buf)?;
        let seg = self.cur.as_mut().expect("segment begun");
        let file = seg.file.as_mut().expect("file open");
        if let Err(e) = file.write_all(&data) {
            // Never leave a partial block in the middle of the file.
            let _ = file.set_len(seg.file_len);
            let _ = file.seek(SeekFrom::Start(seg.file_len));
            return Err(e.into());
        }
        seg.file_len += data.len() as u64;
        seg.dirty = true;
        self.bytes_written_total += data.len() as u64;
        self.buf.clear();
        self.last_block = mono;
        Ok(())
    }

    fn fsync(&mut self, mono: u64) -> Result<(), TapeError> {
        let seg = self.cur.as_mut().expect("segment begun");
        if let Some(f) = seg.file.as_mut() {
            f.sync_all()?;
        }
        seg.dirty = false;
        self.last_fsync = mono;
        Ok(())
    }

    /// Seal the open segment (no-op when none is open).
    pub fn rotate(&mut self) -> Result<(), TapeError> {
        if self.cur.is_none() {
            return Ok(());
        }
        if !self.cur.as_ref().expect("cur").seal_queued {
            let (wall, mono) = self.clock.now();
            let seg = self.cur.as_mut().expect("cur");
            let index: Map<String, Value> = seg
                .market_index
                .iter()
                .map(|(k, (n, a, b))| {
                    (
                        k.clone(),
                        json!({"n": n, "first_rec_idx": a, "last_rec_idx": b}),
                    )
                })
                .collect();
            let payload = json!({
                "chain": hex(&self.chain),
                "n_records": seg.nrec,
                "first_rec_idx": seg.first_idx,
                "last_rec_idx": self.next_idx - 1,
                "market_index": Value::Object(index),
            })
            .to_string();
            let idx = self.next_idx;
            self.next_idx += 1;
            encode_record_into(
                &mut self.buf,
                KIND_SEAL,
                self.conn_gen,
                idx,
                wall,
                mono,
                payload.as_bytes(),
            );
            self.cur.as_mut().expect("cur").seal_queued = true;
        }
        let (_, mono) = self.clock.now();
        self.write_block(mono)?;
        self.fsync(mono)?;
        let seg = self.cur.as_mut().expect("cur");
        seg.file = None; // closes the file
        let final_path = seg.open_path.with_extension("");
        fs::rename(&seg.open_path, &final_path)?;
        fsync_dir(final_path.parent().expect("dir"))?;
        self.cur = None;
        Ok(())
    }

    /// Seal and mark closed. After success `append` must not be called again.
    pub fn close(&mut self) -> Result<(), TapeError> {
        if self.closed {
            return Ok(());
        }
        self.rotate()?;
        self.closed = true;
        // Release the single-writer lock now (Python `close` does the same) so a restart in
        // the same process can reopen the stream.
        let _ = self._lock.unlock();
        Ok(())
    }
}

fn seal_dict(chain: &Chain, non_seal: &[&Record]) -> Value {
    let mut index: BTreeMap<String, (u64, u64, u64)> = BTreeMap::new();
    for r in non_seal {
        if r.kind == KIND_WS_FRAME
            && let Some(t) = market_of_ws_frame(&r.payload)
        {
            let e = index.entry(t).or_insert((0, r.rec_idx, r.rec_idx));
            e.0 += 1;
            e.2 = r.rec_idx;
        }
    }
    let idx: Map<String, Value> = index
        .into_iter()
        .map(|(k, (n, a, b))| (k, json!({"n": n, "first_rec_idx": a, "last_rec_idx": b})))
        .collect();
    json!({
        "chain": hex(chain),
        "n_records": non_seal.len(),
        "first_rec_idx": non_seal.first().map(|r| r.rec_idx).unwrap_or(0),
        "last_rec_idx": non_seal.last().map(|r| r.rec_idx).unwrap_or(0),
        "market_index": Value::Object(idx),
    })
}

pub fn fsync_dir(path: &Path) -> io::Result<()> {
    File::open(path)?.sync_all()
}

/// 16 random bytes from the OS (falls back to a time/pid hash if `/dev/urandom` is unreadable).
pub fn random_16() -> [u8; 16] {
    let mut b = [0u8; 16];
    if let Ok(mut f) = File::open("/dev/urandom")
        && f.read_exact(&mut b).is_ok()
    {
        return b;
    }
    let mut h = Sha256::new();
    h.update(
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0)
            .to_le_bytes(),
    );
    h.update(std::process::id().to_le_bytes());
    let d: [u8; 32] = h.finalize().into();
    b.copy_from_slice(&d[..16]);
    b
}

/// Host boot identifier hash (zero if unavailable).
pub fn boot_id_bytes() -> [u8; 16] {
    let raw = if cfg!(target_os = "macos") {
        std::process::Command::new("/usr/sbin/sysctl")
            .args(["-n", "kern.boottime"])
            .output()
            .ok()
            .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string())
            .unwrap_or_default()
    } else {
        fs::read_to_string("/proc/sys/kernel/random/boot_id")
            .map(|s| s.trim().to_string())
            .unwrap_or_default()
    };
    if raw.is_empty() {
        return [0u8; 16];
    }
    let d: [u8; 32] = Sha256::digest(raw.as_bytes()).into();
    d[..16].try_into().expect("16")
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};

    static N: AtomicU64 = AtomicU64::new(0);

    pub(crate) fn test_dir(tag: &str) -> PathBuf {
        let n = N.fetch_add(1, Ordering::Relaxed);
        let d = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("test-tmp")
            .join(format!("{tag}-{}-{n}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    fn clock() -> StepClock {
        StepClock::new(1_790_000_000_000_000_000, 1_000, 1_000_000)
    }

    fn cfg() -> WriterConfig {
        WriterConfig {
            block_interval_ns: 0,
            boot_id: Some([7; 16]),
            ..WriterConfig::default()
        }
    }

    fn frame(i: u64, ticker: &str) -> Vec<u8> {
        json!({"type": "orderbook_delta", "sid": 1, "seq": i, "msg": {
            "market_ticker": ticker, "price_dollars": "0.6000", "delta_fp": "1.00", "side": "yes"}})
        .to_string()
        .into_bytes()
    }

    fn put_frame(w: &mut TapeWriter<StepClock>, i: u64) {
        let p = frame(i, "KXNBAGAME-26OCT06MIATOR-MIA");
        w.append_with(
            KIND_WS_FRAME,
            &p,
            Append {
                market: Some("KXNBAGAME-26OCT06MIATOR-MIA"),
                ..Default::default()
            },
        );
        w.tick(false).unwrap();
    }

    fn open(root: &Path) -> TapeWriter<StepClock> {
        TapeWriter::open(root, STREAM_KALSHI, cfg(), clock()).unwrap()
    }

    fn kdir(root: &Path) -> PathBuf {
        root.join("tape").join("kalshi")
    }

    #[test]
    fn round_trip_seal_and_verbatim() {
        let root = test_dir("rt");
        let mut w = open(&root);
        for i in 1..=200 {
            put_frame(&mut w, i);
        }
        w.append(KIND_QUALITY, br#"{"ev":"SEQ_GAP"}"#);
        w.close().unwrap();
        let segs = list_segments(&kdir(&root), false);
        assert_eq!(segs.len(), 1);
        let seg = read_segment(&segs[0]).unwrap();
        assert!(seg.sealed && !seg.torn_tail);
        assert!(
            seg.records
                .iter()
                .enumerate()
                .all(|(i, r)| r.rec_idx == i as u64)
        );
        let frames: Vec<_> = seg
            .records
            .iter()
            .filter(|r| r.kind == KIND_WS_FRAME)
            .collect();
        assert_eq!(frames[0].payload, frame(1, "KXNBAGAME-26OCT06MIATOR-MIA"));
        let rep = verify_segment(&segs[0], None);
        assert!(rep.ok, "{:?}", rep.errors);
        let idx = &seg.seal().unwrap()["market_index"]["KXNBAGAME-26OCT06MIATOR-MIA"];
        assert_eq!(idx["n"], 200);
        assert_eq!(idx["first_rec_idx"], 0);
    }

    #[test]
    fn json_keys_are_sorted_and_compact() {
        let root = test_dir("json");
        let mut w = open(&root);
        w.checkpoint(Map::new());
        w.close().unwrap();
        let seg = read_segment(&list_segments(&kdir(&root), false)[0]).unwrap();
        let cp = seg
            .records
            .iter()
            .find(|r| r.kind == KIND_CHECKPOINT)
            .unwrap();
        let s = String::from_utf8(cp.payload.clone()).unwrap();
        assert!(s.starts_with(r#"{"chain":""#), "{s}");
        assert!(!s.contains(": "));
    }

    #[test]
    fn http_resp_payload_round_trip() {
        let meta = json!({"source": "kalshi_rest", "status": 200, "url": "https://x/y"});
        let p = http_resp_payload_value(&meta, br#"{"orderbook":{}}"#);
        let (m2, b2) = parse_http_resp(&p).unwrap();
        assert_eq!(m2, meta);
        assert_eq!(b2, br#"{"orderbook":{}}"#);
        assert_eq!(
            parse_http_resp(&http_resp_payload("{}", b"x")).unwrap().1,
            b"x"
        );
    }

    #[test]
    fn torn_tail_is_recovered_and_marked() {
        let root = test_dir("torn");
        let mut w = open(&root);
        for i in 1..=50 {
            put_frame(&mut w, i);
        }
        w.flush().unwrap();
        let open_path = list_segments(&kdir(&root), true).pop().unwrap();
        assert!(open_path.to_string_lossy().ends_with(".mkt.open"));
        let mut f = OpenOptions::new().append(true).open(&open_path).unwrap();
        f.write_all(&999u32.to_le_bytes()).unwrap();
        f.write_all(&4000u32.to_le_bytes()).unwrap();
        f.write_all(b"partial").unwrap();
        drop(f);
        drop(w); // process death releases the lock
        let mut w2 = open(&root);
        let segs = list_segments(&kdir(&root), false);
        let first = read_segment(&segs[0]).unwrap();
        assert!(first.sealed);
        let evs: Vec<String> = first
            .records
            .iter()
            .filter(|r| r.kind == KIND_QUALITY)
            .map(|r| r.json().unwrap()["ev"].as_str().unwrap().to_string())
            .collect();
        assert!(evs.contains(&"TORN_TAIL_TRUNCATED".to_string()));
        assert!(evs.contains(&"UNSEALED_RECOVERED".to_string()));
        assert_eq!(
            first
                .records
                .iter()
                .filter(|r| r.kind == KIND_WS_FRAME)
                .count(),
            50
        );
        assert!(verify_segment(&segs[0], None).ok);
        put_frame(&mut w2, 51);
        w2.close().unwrap();
        let reps = verify_stream(&kdir(&root));
        assert!(reps.iter().all(|r| r.ok), "{reps:?}");
        let all = read_all_records(&list_segments(&kdir(&root), false)).unwrap();
        assert!(
            all.iter()
                .enumerate()
                .all(|(i, (_, r))| r.rec_idx == i as u64)
        );
    }

    #[test]
    fn unsealed_without_torn_tail_is_recovered() {
        let root = test_dir("unsealed");
        let mut w = open(&root);
        for i in 1..=10 {
            put_frame(&mut w, i);
        }
        w.flush().unwrap();
        drop(w);
        let w2 = open(&root);
        let segs = list_segments(&kdir(&root), false);
        let first = read_segment(&segs[0]).unwrap();
        let evs: Vec<String> = first
            .records
            .iter()
            .filter(|r| r.kind == KIND_QUALITY)
            .map(|r| r.json().unwrap()["ev"].as_str().unwrap().to_string())
            .collect();
        assert_eq!(evs, vec!["UNSEALED_RECOVERED".to_string()]);
        assert!(first.seal().unwrap()["market_index"]["KXNBAGAME-26OCT06MIATOR-MIA"]["n"] == 10);
        drop(w2);
        // the new incarnation's own open segment is itself recoverable
        let w3 = open(&root);
        drop(w3);
        let reps = verify_stream(&kdir(&root));
        assert!(reps.iter().all(|r| r.ok), "{reps:?}");
    }

    #[test]
    fn crash_with_unflushed_block_loses_only_the_memory_block() {
        let root = test_dir("crash");
        let mut w = TapeWriter::open(
            &root,
            STREAM_KALSHI,
            WriterConfig {
                block_interval_ns: 3_600_000_000_000,
                checkpoint_every_records: u64::MAX,
                ..WriterConfig::default()
            },
            clock(),
        )
        .unwrap();
        for i in 0..10 {
            w.append(KIND_WS_FRAME, &frame(i, "T"));
        }
        w.flush().unwrap();
        for i in 10..15 {
            w.append(KIND_WS_FRAME, &frame(i, "T"));
        }
        drop(w);
        let mut w2 = open(&root);
        w2.close().unwrap();
        let all = read_all_records(&list_segments(&kdir(&root), false)).unwrap();
        assert_eq!(
            all.iter().filter(|(_, r)| r.kind == KIND_WS_FRAME).count(),
            10
        );
        assert!(
            all.iter()
                .enumerate()
                .all(|(i, (_, r))| r.rec_idx == i as u64)
        );
    }

    #[test]
    fn corrupt_middle_block_is_an_error() {
        let root = test_dir("mid");
        let mut w = open(&root);
        for i in 1..30 {
            put_frame(&mut w, i);
            w.flush().unwrap();
        }
        w.close().unwrap();
        let seg = list_segments(&kdir(&root), false).remove(0);
        let mut raw = fs::read(&seg).unwrap();
        raw[HEADER_LEN + 20] ^= 0xFF;
        fs::write(&seg, raw).unwrap();
        let rep = verify_segment(&seg, None);
        assert!(!rep.ok && !rep.errors.is_empty());
    }

    #[test]
    fn bit_flip_in_payload_is_detected() {
        let root = test_dir("flip");
        let mut w = open(&root);
        for i in 1..6 {
            put_frame(&mut w, i);
        }
        w.close().unwrap();
        let seg = list_segments(&kdir(&root), false).remove(0);
        let mut raw = fs::read(&seg).unwrap();
        let n = raw.len();
        raw[n - 30] ^= 0x01;
        fs::write(&seg, raw).unwrap();
        assert!(!verify_segment(&seg, None).ok);
    }

    #[test]
    fn crc_corruption_inside_a_decodable_block_is_detected() {
        // Re-encode a block whose record CRC is wrong but whose zstd frame is valid.
        let rec = Record::new(KIND_QUALITY, 0, 0, 1, 1, b"{}".to_vec());
        let mut enc = encode_record(&rec);
        let n = enc.len();
        enc[n - 1] ^= 0xFF;
        let err = parse_records(&enc).unwrap_err();
        assert!(err.to_string().contains("crc"), "{err}");
    }

    #[test]
    fn chain_continues_across_rotation_and_restart() {
        let root = test_dir("chain");
        let mut w = TapeWriter::open(
            &root,
            STREAM_KALSHI,
            WriterConfig {
                rotate_ns: 0,
                block_interval_ns: 0,
                ..WriterConfig::default()
            },
            clock(),
        )
        .unwrap();
        for i in 1..25 {
            put_frame(&mut w, i);
        }
        w.close().unwrap();
        let mut w2 = open(&root);
        for i in 25..40 {
            put_frame(&mut w2, i);
        }
        w2.close().unwrap();
        let d = kdir(&root);
        let reps = verify_stream(&d);
        assert!(reps.len() > 2);
        assert!(reps.iter().all(|r| r.ok), "{reps:?}");
        let seqs: Vec<u64> = read_all_records(&list_segments(&d, false))
            .unwrap()
            .iter()
            .filter(|(_, r)| r.kind == KIND_WS_FRAME)
            .map(|(_, r)| r.json().unwrap()["seq"].as_u64().unwrap())
            .collect();
        assert_eq!(seqs, (1..40).collect::<Vec<_>>());
    }

    #[test]
    fn rotation_by_size_and_by_utc_day() {
        let root = test_dir("rot");
        let mut w = TapeWriter::open(
            &root,
            STREAM_KALSHI,
            WriterConfig {
                rotate_bytes: 300,
                block_interval_ns: 0,
                ..WriterConfig::default()
            },
            clock(),
        )
        .unwrap();
        for i in 1..40 {
            put_frame(&mut w, i);
        }
        w.close().unwrap();
        assert!(list_segments(&kdir(&root), false).len() > 1);
        assert!(verify_stream(&kdir(&root)).iter().all(|r| r.ok));

        // UTC midnight: start 1 s before midnight, 1 ms per clock call.
        let root = test_dir("rotday");
        let midnight = timeutil::days_from_civil(2026, 10, 7) * 86_400 * 1_000_000_000;
        let mut w = TapeWriter::open(
            &root,
            STREAM_KALSHI,
            cfg(),
            StepClock::new(midnight - 1_000_000_000, 0, 1_000_000),
        )
        .unwrap();
        for i in 1..2500 {
            put_frame(&mut w, i);
        }
        w.close().unwrap();
        let segs = list_segments(&kdir(&root), false);
        let days: Vec<String> = segs
            .iter()
            .map(|p| {
                p.parent()
                    .unwrap()
                    .file_name()
                    .unwrap()
                    .to_string_lossy()
                    .to_string()
            })
            .collect();
        assert!(
            days.contains(&"2026-10-06".to_string()) && days.contains(&"2026-10-07".to_string()),
            "{days:?}"
        );
        assert!(verify_stream(&kdir(&root)).iter().all(|r| r.ok));
    }

    #[test]
    fn restart_continuity_of_idx_conn_gen_and_chain() {
        let root = test_dir("cont");
        let mut w = open(&root);
        w.new_connection();
        let g = w.new_connection();
        w.append(KIND_WS_FRAME, &frame(1, "T"));
        w.close().unwrap();
        let last_idx_before = {
            let all = read_all_records(&list_segments(&kdir(&root), false)).unwrap();
            all.last().unwrap().1.rec_idx
        };
        let mut w2 = open(&root);
        assert!(w2.conn_gen() >= g);
        assert!(w2.next_rec_idx() > last_idx_before);
        w2.close().unwrap();
        let all = read_all_records(&list_segments(&kdir(&root), false)).unwrap();
        assert!(
            all.iter().any(
                |(_, r)| r.kind == KIND_QUALITY && r.json().unwrap()["ev"] == "PROCESS_RESTART"
            )
        );
        assert!(verify_stream(&kdir(&root)).iter().all(|r| r.ok));
    }

    #[test]
    fn reopen_without_new_data_does_not_mutate_sealed_segments() {
        let root = test_dir("idem");
        let mut w = open(&root);
        w.append(KIND_WS_FRAME, &frame(1, "T"));
        w.close().unwrap();
        let first = list_segments(&kdir(&root), false).remove(0);
        let before = fs::read(&first).unwrap();
        for _ in 0..3 {
            let mut w = open(&root);
            w.close().unwrap();
        }
        assert_eq!(fs::read(&first).unwrap(), before);
        assert!(verify_stream(&kdir(&root)).iter().all(|r| r.ok));
    }

    #[test]
    fn second_writer_is_refused() {
        let root = test_dir("lock");
        let w = open(&root);
        let err = TapeWriter::open(
            &root,
            STREAM_KALSHI,
            WriterConfig {
                lock_wait_ns: 0,
                ..cfg()
            },
            clock(),
        )
        .err()
        .unwrap();
        assert!(matches!(err, TapeError::Locked(_)), "{err}");
        drop(w);
        open(&root); // released on drop
    }

    #[test]
    fn checkpoint_carries_chain_before_itself() {
        let root = test_dir("cp");
        let mut w = TapeWriter::open(
            &root,
            STREAM_KALSHI,
            WriterConfig {
                checkpoint_every_records: 7,
                block_interval_ns: 0,
                ..WriterConfig::default()
            },
            clock(),
        )
        .unwrap();
        for i in 1..50 {
            put_frame(&mut w, i);
        }
        w.close().unwrap();
        let segs = list_segments(&kdir(&root), false);
        let seg = read_segment(&segs[0]).unwrap();
        assert!(
            seg.records
                .iter()
                .filter(|r| r.kind == KIND_CHECKPOINT)
                .count()
                >= 5
        );
        assert!(verify_segment(&segs[0], None).ok);
    }

    #[test]
    fn random_payloads_survive_verbatim() {
        let root = test_dir("rand");
        let mut state = 7u64;
        let mut next = || {
            state = state
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            (state >> 33) as u32
        };
        let payloads: Vec<Vec<u8>> = (0..200)
            .map(|_| (0..(next() % 600)).map(|_| (next() & 0xFF) as u8).collect())
            .collect();
        let mut w = TapeWriter::open(&root, STREAM_ESPN, cfg(), clock()).unwrap();
        for p in &payloads {
            w.append(KIND_HTTP_RESP, p);
            w.tick(false).unwrap();
        }
        w.close().unwrap();
        let got: Vec<Vec<u8>> =
            read_all_records(&list_segments(&root.join("tape").join("espn"), false))
                .unwrap()
                .into_iter()
                .filter(|(_, r)| r.kind == KIND_HTTP_RESP)
                .map(|(_, r)| r.payload)
                .collect();
        assert_eq!(got, payloads);
    }

    #[test]
    fn unreadable_open_segment_is_kept_as_corrupt() {
        let root = test_dir("badhdr");
        let mut w = open(&root);
        w.append(KIND_WS_FRAME, &frame(1, "T"));
        w.close().unwrap();
        let day = list_segments(&kdir(&root), false)[0]
            .parent()
            .unwrap()
            .to_path_buf();
        fs::write(day.join("seg_00000009.mkt.open"), b"junk").unwrap();
        let mut w2 = open(&root);
        w2.close().unwrap();
        assert!(day.join("seg_00000009.mkt.open.corrupt").exists());
        let all = read_all_records(&list_segments(&kdir(&root), false)).unwrap();
        assert!(all.iter().any(
            |(_, r)| r.kind == KIND_QUALITY && r.json().unwrap()["ev"] == "SEGMENT_UNREADABLE"
        ));
        // new segments must not reuse the corrupt file's sequence number
        assert!(
            list_segments(&kdir(&root), false)
                .iter()
                .all(|p| !p.ends_with("seg_00000009.mkt"))
        );
    }

    #[test]
    fn header_codec_round_trip() {
        let h = Header {
            stream_kind: 1,
            segment_seq: 9,
            first_rec_idx: 77,
            created_wall_ns: -5,
            created_mono_ns: 6,
            incarnation_id: [1; 16],
            boot_id: [2; 16],
            prev_chain: [3; 32],
            version: 1,
            flags: 0,
        };
        let b = encode_header(&h);
        assert_eq!(&b[0..8], b"MKTAPE01");
        assert_eq!(b[10], 128);
        assert_eq!(parse_header(&b).unwrap(), h);
        assert!(parse_header(&b[..100]).is_err());
        let mut bad = b;
        bad[0] = b'X';
        assert!(parse_header(&bad).is_err());
    }

    #[test]
    fn market_of_frame_matches_python_semantics() {
        assert_eq!(
            market_of_ws_frame(br#"{"msg":{"market_ticker":"A"}}"#).as_deref(),
            Some("A")
        );
        assert_eq!(
            market_of_ws_frame(br#"{"msg":{"ticker":"B"}}"#).as_deref(),
            Some("B")
        );
        assert_eq!(
            market_of_ws_frame(br#"{"msg":{"market_ticker":"","ticker":"B"}}"#).as_deref(),
            Some("B")
        );
        assert_eq!(market_of_ws_frame(br#"{"msg":5}"#), None);
        assert_eq!(market_of_ws_frame(b"not json"), None);
    }
}
