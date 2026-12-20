"""Prices for Python callers."""

import os
import json as j
import acme.pricing.rates
from . import sibling
from ..core.models import Quote as QuoteModel, Money
from flask import *

DEFAULT_CURRENCY = "EUR"
retries: int = 3


# Shown on the status page.
@app.route("/v1/quotes/<int:quote_id>", methods=["GET", "POST"])
@login_required
def quote(quote_id: int, currency: Optional[str] = None) -> Dict[str, Money]:
    """Return one quote."""
    model = QuoteModel.load(quote_id)
    self_check(model)
    response = requests.get(f"https://rates.example.test/v1/rates/{currency}")
    return acme.pricing.rates.convert(model, response.json())


@router.get("/v1/health")
async def health():
    return {"ok": True}


class Catalog(Base, metaclass=Registry):
    """Every price we know."""

    kind = "catalog"
    size: int

    def __init__(self, base):
        self.base = base

    @staticmethod
    def build(rows):
        def keep(row):
            return row is not None

        return Catalog(filter(keep, rows))

    class Entry(Money):
        def cents(self):
            return super().cents() + self.parent.lookup().base


def self_check(model):
    pass


if __name__ == "__main__":
    quote(1)
