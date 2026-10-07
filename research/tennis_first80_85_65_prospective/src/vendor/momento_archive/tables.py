"""Explicit Arrow schemas and sort keys for every archive table. See schemas/tables_v1.md.

Every column is declared here, in order. The order is part of the format: it is the column
order used by ``content_hash`` and by the Parquet writer. Integers only: prices are
``*_e4`` (USD x 10 000) and quantities are ``*_h`` (hundredths of a contract).
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass

import pyarrow as pa

TABLES_VERSION = "tables-v1.1.0"

_TYPES = {"i8": pa.int64(), "i4": pa.int32(), "s": pa.string(), "b": pa.bool_()}


@dataclass(frozen=True)
class Col:
    name: str
    kind: str          # i8 | i4 | s | b
    nullable: bool = False

    @property
    def type(self) -> pa.DataType:
        return _TYPES[self.kind]


@dataclass(frozen=True)
class TableDef:
    name: str
    cols: tuple[Col, ...]
    sort_key: tuple[str, ...]

    @property
    def names(self) -> list[str]:
        return [c.name for c in self.cols]

    @property
    def schema(self) -> pa.Schema:
        return pa.schema([pa.field(c.name, c.type, nullable=c.nullable) for c in self.cols])


def _cols(spec: str) -> tuple[Col, ...]:
    """``"name:kind[?]"`` space separated; trailing ``?`` means nullable."""
    out = []
    for tok in spec.split():
        name, kind = tok.split(":")
        nullable = kind.endswith("?")
        out.append(Col(name, kind.rstrip("?"), nullable))
    return tuple(out)


# Every row that derives from one tape record carries the provenance columns
# rec_idx, conn_gen, wall_ns, mono_ns, incarnation (hex), seg_seq.

SNAPSHOTS = TableDef(
    "snapshots",
    _cols("rec_idx:i8 ticker:s gen:i4 conn_gen:i4 sid:i8 seq:i8 wall_ns:i8 mono_ns:i8 incarnation:s "
          "seg_seq:i4 src_ts_ms:i8? side:s price_e4:i4 qty_h:i8 price_raw:s qty_raw:s reason:s"),
    ("rec_idx", "ticker", "side", "price_e4"),
)
DELTAS = TableDef(
    "deltas",
    _cols("rec_idx:i8 ticker:s gen:i4 conn_gen:i4 sid:i8 seq:i8 wall_ns:i8 mono_ns:i8 incarnation:s "
          "seg_seq:i4 src_ts_ms:i8? side:s? price_e4:i4? delta_h:i8? price_raw:s? delta_raw:s? "
          "applied:b reject_reason:s? trust:s"),
    ("rec_idx",),
)
TRADES = TableDef(
    "trades",
    _cols("rec_idx:i8 item_idx:i4 source:s ticker:s conn_gen:i4 sid:i8? seq:i8? wall_ns:i8 mono_ns:i8 "
          "incarnation:s seg_seq:i4 src_ts_ms:i8? trade_id:s? yes_price_e4:i4? no_price_e4:i4? "
          "count_h:i8? taker_side:s? side_raw:s? is_block_trade:b? raw_msg_json:s"),
    ("wall_ns", "rec_idx", "item_idx"),
)
TICKER_UPDATES = TableDef(
    "ticker_updates",
    _cols("rec_idx:i8 ticker:s conn_gen:i4 sid:i8? wall_ns:i8 mono_ns:i8 incarnation:s seg_seq:i4 "
          "src_ts_ms:i8? price_e4:i4? yes_bid_e4:i4? yes_ask_e4:i4? volume_h:i8? open_interest_h:i8? "
          "raw_msg_json:s"),
    ("rec_idx",),
)
STATUS = TableDef(
    "status",
    _cols("rec_idx:i8 item_idx:i4 ticker:s? source:s conn_gen:i4 wall_ns:i8 mono_ns:i8 incarnation:s "
          "seg_seq:i4 event_type:s status:s? result:s? raw_msg_json:s"),
    ("rec_idx", "item_idx"),
)
QUALITY_EVENTS = TableDef(
    "quality_events",
    _cols("rec_idx:i8 item_idx:i4 wall_ns:i8 mono_ns:i8 conn_gen:i4 incarnation:s seg_seq:i4 ticker:s? "
          "source:s ev:s detail_json:s"),
    ("rec_idx", "item_idx"),
)
BOOK_GENERATIONS = TableDef(
    "book_generations",
    _cols("ticker:s gen:i4 start_rec_idx:i8 end_rec_idx:i8 start_reason:s end_reason:s completeness:s "
          "n_deltas_applied:i8 n_deltas_rejected:i8 start_wall_ns:i8 end_wall_ns:i8 conn_gen:i4 sid:i8 "
          "verified_rec_idx:i8 verified_wall_ns:i8 end_explained_by:s?"),
    ("ticker", "gen"),
)
TOPBOOK = TableDef(
    "topbook",
    _cols("rec_idx:i8 ticker:s gen:i4 conn_gen:i4 wall_ns:i8 mono_ns:i8 incarnation:s seg_seq:i4 "
          "best_bid_e4:i4? bid_qty_h:i8? best_ask_e4:i4? ask_qty_h:i8? mid2_e4:i4? spread_e4:i4? "
          "trust:s depth_bid_3_qty_h:i8 depth_bid_5_qty_h:i8 depth_ask_3_qty_h:i8 depth_ask_5_qty_h:i8"),
    ("rec_idx", "ticker", "gen"),
)
REST_BOOKS = TableDef(
    "rest_books",
    _cols("rec_idx:i8 ticker:s req_start_wall_ns:i8? resp_recv_wall_ns:i8 http_status:i4 parse_ok:b "
          "best_bid_e4:i4? bid_qty_h:i8? best_ask_e4:i4? ask_qty_h:i8? levels_yes:i4? levels_no:i4? "
          "body_sha256:s matches_replay:b?"),
    ("rec_idx", "ticker"),
)

# Derived (Tier 2) tables.
CANDLES_1M = TableDef(
    "candles_1m",
    _cols("ticker:s period_end_ts:i8 yes_bid_open_e4:i4? yes_bid_high_e4:i4? yes_bid_low_e4:i4? "
          "yes_bid_close_e4:i4? yes_ask_open_e4:i4? yes_ask_high_e4:i4? yes_ask_low_e4:i4? "
          "yes_ask_close_e4:i4? price_open_e4:i4? price_high_e4:i4? price_low_e4:i4? "
          "price_close_e4:i4? volume_h:i8 n_trades:i4 n_events:i4 n_untrusted_events:i4"),
    ("ticker", "period_end_ts"),
)
CANDLE_DIFF = TableDef(
    "candle_diff",
    _cols("ticker:s period_end_ts:i8 field:s kind:s archive_value:i8? venue_value:i8? delta:i8?"),
    ("ticker", "period_end_ts", "field"),
)

REPLAY_TABLE_NAMES = (
    "snapshots", "deltas", "trades", "ticker_updates", "status", "quality_events",
    "book_generations", "topbook", "rest_books",
)
TABLES: dict[str, TableDef] = {
    t.name: t for t in (
        SNAPSHOTS, DELTAS, TRADES, TICKER_UPDATES, STATUS, QUALITY_EVENTS, BOOK_GENERATIONS,
        TOPBOOK, REST_BOOKS, CANDLES_1M, CANDLE_DIFF,
    )
}

assert array("i").itemsize == 4 and array("q").itemsize == 8


def schema_of(name: str) -> pa.Schema:
    return TABLES[name].schema


def empty_table(name: str) -> pa.Table:
    return TABLES[name].schema.empty_table()


class Builder:
    """Column-wise row accumulator. Non-null integer columns use ``array`` (compact, fast)."""

    __slots__ = ("tdef", "cols", "add")

    def __init__(self, tdef: TableDef):
        self.tdef = tdef
        self.cols: list = []
        for c in tdef.cols:
            if not c.nullable and c.kind == "i8":
                self.cols.append(array("q"))
            elif not c.nullable and c.kind == "i4":
                self.cols.append(array("i"))
            else:
                self.cols.append([])
        # Row append specialised per table: ``add(v0, v1, ...)`` with direct bound-method calls (the
        # argument count is enforced by the generated signature).
        names = {f"a{i}": c.append for i, c in enumerate(self.cols)}
        src = "def add({}):\n{}\n".format(
            ", ".join(f"v{i}" for i in range(len(self.cols))),
            "\n".join(f"    a{i}(v{i})" for i in range(len(self.cols))))
        exec(src, names)       # noqa: S102 - source is generated from the declared column count only
        self.add = names["add"]

    def __len__(self) -> int:
        return len(self.cols[0]) if self.cols else 0

    def to_arrow(self) -> pa.Table:
        arrays = []
        n = len(self)
        for c, data in zip(self.tdef.cols, self.cols):
            typ = c.type
            if isinstance(data, array):
                arrays.append(pa.Array.from_buffers(typ, n, [None, pa.py_buffer(data)]))
            else:
                arrays.append(pa.array(data, type=typ))
        return pa.Table.from_arrays(arrays, schema=self.tdef.schema)


def sort_table(name: str, table: pa.Table) -> pa.Table:
    """Sort by the declared key with a stable row-order tie break (so output is deterministic)."""
    tdef = TABLES[name]
    n = table.num_rows
    if n <= 1:
        return table
    tmp = table.append_column("__row", pa.array(range(n), type=pa.int64()))
    keys = [(k, "ascending") for k in tdef.sort_key] + [("__row", "ascending")]
    return tmp.sort_by(keys).drop_columns(["__row"])
