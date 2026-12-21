require "json"
require_relative "lib/rates"

# Prices for Ruby callers.
module Acme
  DEFAULT_CURRENCY = "EUR"

  # Looks prices up.
  class Client < Base::Resource
    include Comparable
    attr_accessor :base, :currency
    attr_reader :id

    def initialize(base)
      @base = base
    end

    # The price of one unit.
    def price(sku, opts = {})
      audit(sku)
      self.round(1)
      Rates.convert(2)
      Acme::Money.new(1).cents
      puts "priced"
      response = HTTP.get("https://rates.example.test/v1/rates")
      response.body
    end

    def self.build(*args) = new(*args)

    class << self
      def default; end
    end

    private

    def audit(sku); end
  end

  module Rates
    def self.convert(cents)
      cents
    end
  end
end

class Acme::Billing::Invoice
  def total; end
end

def run
  Acme::Client.new(1).price("a")
end

get "/v1/quotes/:id" do
  run
end
