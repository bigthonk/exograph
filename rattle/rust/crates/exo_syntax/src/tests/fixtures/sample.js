const express = require("express");
const { PricingClient, round: roundCents } = require("./pricing");
const axios = require("axios");

const app = express();
const LIMIT = 500;
let requests = 0;

/**
 * Renders one quote.
 */
class QuoteView extends BaseView {
  static count = 0;
  #secret = 1;
  format = (cents) => `${cents} cents`;

  constructor(sku) {
    super();
    this.sku = sku;
  }

  render() {
    return this.format(roundCents(new PricingClient().price(this.sku)));
  }

  get label() {
    return "quote";
  }
}

// Shows one quote.
async function showQuote(req, res) {
  const upstream = await axios.get(`https://rates.example.test/v1/rates/${req.params.id}`);
  res.json(new QuoteView(req.params.id).render());
}

const createQuote = async (req, res) => {
  await fetch("/v1/audit", { method: "POST" });
  res.status(201).end();
};

app.get("/v1/quotes/:id", authenticate, showQuote);
app.post("/v1/quotes", createQuote);

function* pages() {}

exports.helper = function (value) {
  return value;
};
QuoteView.prototype.reset = function () {};
module.exports = { app, QuoteView };

function Page() {
  return (
    <Layout title="Quotes">
      <QuoteView sku="1" />
      <div className="x" />
    </Layout>
  );
}
