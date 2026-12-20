//! The explicit limit on work. Every loop of the diff that depends on the input spends
//! from one counter, so a diff ends after a known number of steps whatever it is given.

/// Why a computation stopped before its result.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Stop {
    /// The work limit was reached.
    Work,
    /// A value left the range the algorithm keeps it in. This is a defect in this crate,
    /// reported instead of panicking.
    Internal,
}

/// Steps left to spend.
#[derive(Clone, Copy, Debug)]
pub(crate) struct Budget {
    left: u64,
}

impl Budget {
    pub(crate) fn new(steps: u64) -> Budget {
        Budget { left: steps }
    }

    pub(crate) fn left(&self) -> u64 {
        self.left
    }

    /// Takes `steps` from the budget; `Stop::Work` when fewer are left.
    pub(crate) fn spend(&mut self, steps: u64) -> Result<(), Stop> {
        if steps > self.left {
            self.left = 0;
            return Err(Stop::Work);
        }
        self.left -= steps;
        Ok(())
    }

    /// As [`Budget::spend`] for a count held as `usize`.
    pub(crate) fn spend_len(&mut self, steps: usize) -> Result<(), Stop> {
        self.spend(u64::try_from(steps).unwrap_or(u64::MAX))
    }
}
