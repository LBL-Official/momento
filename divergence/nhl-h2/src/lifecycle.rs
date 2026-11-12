//! Pure position lifecycle: entry -> partial/full fills -> passive exit(s) -> carry to settlement, with rejects, cancel races, connection loss and restart reconciliation.
//! Facts it encodes (verified on the Kalshi demo host): GTC `reduce_only` is refused, so the passive exit is a plain post-only GTC bid whose quantity this machine caps at the
//! currently filled-but-not-yet-exit-covered inventory (it can never open a YES position); a post-only price at/over the ask is refused; a cancel acknowledgment can arrive after
//! more fills (the race), and those fills still count. Nothing here performs I/O: the live engine and the replay harness both feed it events and execute its actions.
use crate::policy::{exit_target_c, net_pnl_c, ExitPolicy};

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Stage { Watching, PostOnlyEntry, WaitingForFill, Partial, PositionOpen, PassiveExit, Settled, Rejected, Canceled, AckUncertain }

#[derive(Debug, Clone, PartialEq)]
pub enum Ev {
    EntrySent,
    Accepted,
    Rejected,
    AckLost,                      // transport failure / 5xx on the entry: the order may or may not exist
    Fill(i64),                    // entry filled quantity (contracts)
    CancelRequested,
    CancelAck,                    // entry cancel acknowledged: no further entry fills
    ExitAccepted(i64),            // passive exit resting for n contracts
    ExitFill(i64),
    ExitCancelAck,
    ConnLost,
    /// restart reconciliation facts from the exchange: contracts held (NO) and entry contracts still resting
    Restart { held: i64, entry_resting: i64, exit_resting: i64 },
    Settle { underdog_won: bool },
}

#[derive(Debug, Clone, PartialEq)]
pub enum Act { PostExit { qty: i64, price_c: i64 }, CancelEntry, CancelExit, Reconcile, Halt(&'static str) }

#[derive(Debug, Clone)]
pub struct Pos {
    pub stage: Stage,
    pub target_qty: i64,
    pub entry_c: i64,
    pub max_notional_c: i64,
    pub filled: i64,
    pub entry_open: bool,
    pub cancel_pending: bool,
    pub exit_c: Option<i64>,
    pub exit_posted: i64,        // contracts covered by resting or filled exits
    pub exit_filled: i64,
    pub exit_open: i64,          // contracts resting in exit orders
    pub pnl_c: Option<f64>,
}

pub fn exit_qty_needed(filled: i64, covered: i64) -> i64 { (filled - covered).max(0) }

impl Pos {
    pub fn new(target_qty: i64, entry_c: i64, max_notional_c: i64) -> Pos {
        Pos { stage: Stage::Watching, target_qty: target_qty.min(max_notional_c / entry_c.max(1)), entry_c, max_notional_c, filled: 0, entry_open: false, cancel_pending: false,
              exit_c: None, exit_posted: 0, exit_filled: 0, exit_open: 0, pnl_c: None }
    }
    pub fn inventory(&self) -> i64 { self.filled - self.exit_filled }
    pub fn notional_c(&self) -> i64 { self.filled * self.entry_c }

    /// `policy` + `fair_no` pick the passive exit price (None = hold to settlement)
    pub fn step(&mut self, ev: Ev, policy: &ExitPolicy, fair_no: f64) -> Vec<Act> {
        let mut acts = vec![];
        match ev {
            Ev::EntrySent => { self.stage = Stage::PostOnlyEntry; self.entry_open = true; }
            Ev::Accepted => { self.stage = Stage::WaitingForFill; self.entry_open = true; }
            Ev::Rejected => { self.stage = Stage::Rejected; self.entry_open = false; }
            Ev::AckLost => { self.stage = Stage::AckUncertain; acts.push(Act::Reconcile); }               // never retry blindly
            Ev::Fill(n) => {
                let n = n.min(self.target_qty - self.filled).max(0);                                      // never exceed the order, hence never the $10 cap
                self.filled += n;
                if self.filled > 0 && self.stage != Stage::PassiveExit { self.stage = if self.filled < self.target_qty && self.entry_open { Stage::Partial } else { Stage::PositionOpen }; }
                if self.filled >= self.target_qty { self.entry_open = false; }
                self.maybe_exit(policy, fair_no, &mut acts);
            }
            Ev::CancelRequested => { self.cancel_pending = true; if self.entry_open { acts.push(Act::CancelEntry); } }
            Ev::CancelAck => {
                self.entry_open = false; self.cancel_pending = false;
                self.stage = if self.exit_open > 0 { Stage::PassiveExit } else if self.filled > 0 { Stage::PositionOpen } else { Stage::Canceled };
            }
            Ev::ExitAccepted(n) => { self.exit_open += n; self.stage = Stage::PassiveExit; }
            Ev::ExitFill(n) => {
                let n = n.min(self.exit_open).max(0);
                self.exit_open -= n; self.exit_filled += n;
                if self.inventory() == 0 && !self.entry_open { self.stage = Stage::Settled; }
            }
            Ev::ExitCancelAck => { self.exit_posted -= self.exit_open; self.exit_open = 0; if self.stage == Stage::PassiveExit { self.stage = if self.filled > 0 { Stage::PositionOpen } else { Stage::Canceled }; } }
            Ev::ConnLost => { self.stage = Stage::AckUncertain; acts.push(Act::Halt("connection lost: no new orders until reconciled")); acts.push(Act::Reconcile); }
            Ev::Restart { held, entry_resting, exit_resting } => {
                // the exchange is the source of truth after a restart: adopt its inventory, never invent fills
                self.filled = held + self.exit_filled; self.entry_open = entry_resting > 0; self.exit_open = exit_resting; self.exit_posted = self.exit_filled + exit_resting;
                self.stage = if exit_resting > 0 { Stage::PassiveExit } else if held > 0 { Stage::PositionOpen } else if entry_resting > 0 { Stage::WaitingForFill } else { Stage::Canceled };
                self.maybe_exit(policy, fair_no, &mut acts);
            }
            Ev::Settle { underdog_won } => {
                if self.exit_open > 0 { acts.push(Act::CancelExit); }
                let xq = self.exit_filled;
                self.pnl_c = Some(net_pnl_c(self.entry_c, self.filled, self.exit_c.map(|c| (c, xq)).filter(|(_, q)| *q > 0), underdog_won));
                self.stage = Stage::Settled;
            }
        }
        acts
    }

    fn maybe_exit(&mut self, policy: &ExitPolicy, fair_no: f64, acts: &mut Vec<Act>) {
        let need = exit_qty_needed(self.filled, self.exit_posted);
        if need == 0 { return; }
        if let Some(px) = exit_target_c(policy, self.entry_c, fair_no) {
            self.exit_c.get_or_insert(px);
            self.exit_posted += need;
            acts.push(Act::PostExit { qty: need, price_c: self.exit_c.unwrap() });
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::policy::EXIT_POLICIES;
    const P2: &ExitPolicy = &EXIT_POLICIES[1];                 // GAIN_2C
    fn pos() -> Pos { Pos::new(12, 78, 1000) }                 // 12 x 78c = $9.36 <= $10
    fn run(p: &mut Pos, evs: Vec<Ev>) -> Vec<Act> { evs.into_iter().flat_map(|e| p.step(e, P2, 0.82)).collect() }

    #[test] fn size_never_exceeds_the_notional_cap() {
        assert_eq!(Pos::new(99, 78, 1000).target_qty, 12);                      // 1000c / 78c
        let mut p = pos(); run(&mut p, vec![Ev::EntrySent, Ev::Accepted, Ev::Fill(50)]);
        assert_eq!(p.filled, 12); assert!(p.notional_c() <= 1000);              // an over-large fill report is clamped to the order
    }
    #[test] fn accepted_then_full_fill_posts_one_exit_for_the_whole_position() {
        let mut p = pos(); let a = run(&mut p, vec![Ev::EntrySent, Ev::Accepted, Ev::Fill(12)]);
        assert_eq!(a, vec![Act::PostExit { qty: 12, price_c: 80 }]); assert_eq!(p.stage, Stage::PositionOpen);
    }
    #[test] fn partial_fills_cover_only_the_filled_inventory() {
        let mut p = pos();
        let a = run(&mut p, vec![Ev::EntrySent, Ev::Accepted, Ev::Fill(5)]);
        assert_eq!(a, vec![Act::PostExit { qty: 5, price_c: 80 }]); assert_eq!(p.stage, Stage::Partial);
        let a = run(&mut p, vec![Ev::ExitAccepted(5), Ev::Fill(4)]);
        assert_eq!(a, vec![Act::PostExit { qty: 4, price_c: 80 }]);             // only the NEW 4 contracts, never more than we hold
        assert!(p.exit_posted <= p.filled);
    }
    #[test] fn rejected_entry_is_terminal_and_has_no_exit() {
        let mut p = pos(); let a = run(&mut p, vec![Ev::EntrySent, Ev::Rejected]);
        assert!(a.is_empty()); assert_eq!(p.stage, Stage::Rejected); assert!(!p.entry_open && p.filled == 0);
    }
    #[test] fn cancel_without_fills_ends_canceled() {
        let mut p = pos(); let a = run(&mut p, vec![Ev::EntrySent, Ev::Accepted, Ev::CancelRequested, Ev::CancelAck]);
        assert_eq!(a, vec![Act::CancelEntry]); assert_eq!(p.stage, Stage::Canceled);
    }
    #[test] fn fills_racing_the_cancel_ack_still_count_and_get_an_exit() {
        let mut p = pos();
        let a = run(&mut p, vec![Ev::EntrySent, Ev::Accepted, Ev::CancelRequested, Ev::Fill(3), Ev::CancelAck, Ev::Fill(2)]);
        assert!(a.contains(&Act::PostExit { qty: 3, price_c: 80 }));            // fill between request and ack: real inventory
        assert_eq!(p.filled, 5);                                                // the late fill after the ack is also real (the venue reported it)
        assert_eq!(p.stage, Stage::PositionOpen);                               // exits for the late fill were requested too
        assert!(a.iter().any(|x| matches!(x, Act::PostExit { qty: 2, .. })));
    }
    #[test] fn delayed_cancel_ack_keeps_entry_open_until_confirmed() {
        let mut p = pos(); run(&mut p, vec![Ev::EntrySent, Ev::Accepted, Ev::CancelRequested]);
        assert!(p.entry_open && p.cancel_pending);                              // not closed on request: only on acknowledgment
        run(&mut p, vec![Ev::CancelAck]); assert!(!p.entry_open && !p.cancel_pending);
    }
    #[test] fn exit_partial_then_complete() {
        let mut p = pos(); run(&mut p, vec![Ev::EntrySent, Ev::Accepted, Ev::Fill(12), Ev::ExitAccepted(12), Ev::ExitFill(5)]);
        assert_eq!((p.exit_filled, p.exit_open, p.inventory()), (5, 7, 7)); assert_eq!(p.stage, Stage::PassiveExit);
        run(&mut p, vec![Ev::ExitFill(7)]); assert_eq!(p.inventory(), 0); assert_eq!(p.stage, Stage::Settled);
    }
    #[test] fn unfilled_exit_inventory_is_carried_to_settlement_and_scored() {
        let mut p = pos(); run(&mut p, vec![Ev::EntrySent, Ev::Accepted, Ev::Fill(12), Ev::ExitAccepted(12), Ev::ExitFill(4)]);
        let a = p.step(Ev::Settle { underdog_won: false }, P2, 0.82);
        assert!(a.contains(&Act::CancelExit)); assert_eq!(p.stage, Stage::Settled);
        let want = net_pnl_c(78, 12, Some((80, 4)), false); assert_eq!(p.pnl_c, Some(want));
        assert!(want < -500.0);                                                 // 8 contracts lost at 78c: a real loss, not an assumed exit
        let mut w = pos(); run(&mut w, vec![Ev::EntrySent, Ev::Accepted, Ev::Fill(12)]);
        w.step(Ev::Settle { underdog_won: true }, P2, 0.82); assert!(w.pnl_c.unwrap() > 200.0);
    }
    #[test] fn lost_ack_never_retries_blindly_and_asks_for_reconciliation() {
        let mut p = pos(); let a = run(&mut p, vec![Ev::EntrySent, Ev::AckLost]);
        assert_eq!(a, vec![Act::Reconcile]); assert_eq!(p.stage, Stage::AckUncertain);
        let a = p.step(Ev::Restart { held: 0, entry_resting: 12, exit_resting: 0 }, P2, 0.82);   // reconcile found the order resting
        assert!(a.is_empty()); assert_eq!(p.stage, Stage::WaitingForFill); assert!(p.entry_open);
    }
    #[test] fn connection_loss_halts_and_reconciles() {
        let mut p = pos(); let a = run(&mut p, vec![Ev::EntrySent, Ev::Accepted, Ev::Fill(6), Ev::ConnLost]);
        assert!(a.iter().any(|x| matches!(x, Act::Halt(_)))); assert!(a.contains(&Act::Reconcile)); assert_eq!(p.stage, Stage::AckUncertain);
    }
    #[test] fn restart_adopts_exchange_inventory_and_posts_missing_exit_cover() {
        let mut p = pos();
        let a = p.step(Ev::Restart { held: 7, entry_resting: 0, exit_resting: 0 }, P2, 0.82);   // 7 contracts held, no exit resting: cover them
        assert_eq!(a, vec![Act::PostExit { qty: 7, price_c: 80 }]); assert_eq!(p.filled, 7);
        let mut q = pos();
        let a = q.step(Ev::Restart { held: 7, entry_resting: 0, exit_resting: 7 }, P2, 0.82);   // exit already resting: nothing duplicated
        assert!(a.is_empty()); assert_eq!(q.stage, Stage::PassiveExit);
    }
    #[test] fn no_room_for_an_exit_means_hold_to_settlement() {
        let mut p = Pos::new(10, 97, 1000);
        let a = p.step(Ev::Fill(10), &EXIT_POLICIES[2], 0.99);                                   // +3c would be 100c: impossible
        assert!(a.is_empty()); assert_eq!(p.stage, Stage::PositionOpen);
    }
    #[test] fn exit_quantity_arithmetic() { assert_eq!(exit_qty_needed(12, 5), 7); assert_eq!(exit_qty_needed(5, 9), 0); }
}
