//! Prices for the fixture organisation.

use std::collections::{BTreeMap as Map, HashMap};
use crate::store::db::*;
use super::util::{self, round};

/// Limits that apply to every quote.
pub mod limits {
    pub const MAX_UNITS: u32 = 500;
    pub static DEFAULT_CURRENCY: &str = "EUR";
}

mod rates;

/// A client for price lookups.
#[derive(Debug, Clone)]
pub struct PricingClient<T: Clone> {
    pub base: u32,
    cache: HashMap<String, T>,
}

pub struct Cents(pub u32);

pub enum Tier {
    Free,
    Paid(u32),
    Custom { floor: u32 },
}

pub trait Priced {
    type Output;

    fn price(&self) -> u32;

    fn doubled(&self) -> u32 {
        self.price() * 2
    }
}

pub type Quotes = Map<String, Cents>;

impl<T: Clone> PricingClient<T> {
    /// A client with nothing cached.
    pub fn new(base: u32) -> Self {
        PricingClient {
            base,
            cache: HashMap::new(),
        }
    }

    #[get("/v1/quotes/{sku}")]
    pub async fn quote(&self, tier: Tier) -> Result<Cents, crate::Error> {
        let units = limits::MAX_UNITS;
        let rounded = round(self.base);
        util::audit(units);
        match tier {
            Tier::Paid(n) => Ok(Cents(n + rounded)),
            _ => Err(crate::Error::refused(format!("no price for {}", describe(&tier)))),
        }
    }
}

impl Priced for PricingClient<u32> {
    type Output = Cents;

    fn price(&self) -> u32 {
        self.base
    }
}

macro_rules! cents {
    ($value:expr) => {
        Cents($value)
    };
}

fn describe<D>(tier: &D) -> String
where
    D: std::fmt::Debug,
{
    let label = |name: &str| name.to_uppercase();
    label(&format!("{tier:?}"))
}

pub fn router() -> Router {
    Router::new()
        .route("/v1/claims/:id", get(show_claim).post(create_claim))
        .route("/v1/health", get(health))
}

async fn show_claim() {}

async fn health() -> &'static str {
    let _ = reqwest::get("https://rates.example.test/v1/rates").await;
    cents!(1);
    "ok"
}

extern "C" {
    fn legacy_total(cents: u32, units: u32) -> u32;
}
