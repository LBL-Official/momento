"""Freezing and the point-in-time guard for live decisions."""
from __future__ import annotations
from .interface import FrozenSnapshot, PregameContract, sha


class PitViolation(ValueError):
    pass


def freeze(state, contract: PregameContract, decision_ns: int, *, avail=(), market=(), constants_id: str = "") -> FrozenSnapshot:
    """Refuse any input received after the decision; hash the rest. The state's receipt_ns is the receipt of its last event."""
    if state.receipt_ns > decision_ns:
        raise PitViolation(f"state includes an event received at {state.receipt_ns} > decision {decision_ns}")
    if contract.cutoff_ns and contract.cutoff_ns > decision_ns:
        raise PitViolation("pregame contract cutoff is after the decision")
    late = [m for m in market if m.receipt_ns > decision_ns]
    if late:
        raise PitViolation(f"{len(late)} market observation(s) received after the decision")
    late_a = [a for a in avail if a.receipt_ns > decision_ns]
    if late_a:
        raise PitViolation(f"{len(late_a)} availability item(s) received after the decision")
    snap = FrozenSnapshot(state=state, contract=contract, decision_ns=int(decision_ns), avail=tuple(avail), market=tuple(market), constants_id=constants_id)
    snap.sha256 = sha(snap.body())
    return snap


def verify(snap: FrozenSnapshot) -> bool:
    return snap.sha256 == sha(snap.body())
