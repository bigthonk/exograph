# frozen_string_literal: true

require "json"
require_relative "lib/helper"
require_relative "./near"
require_relative "../far"
load "tasks.rake"
require name
require File.expand_path("x", __dir__)

# The outer module.
module Outer
  # First in body: no doc for the class.
  class Inner < Base::Thing
    include Comparable
    extend Forwardable, Outer::Helpers
    prepend lower_case

    # The limit.
    LIMIT = 10
    NAMES = %w[a b c].freeze
    TABLE = {
      one: 1,
      two: compute(2),
    }

    # Readers.
    attr_reader :name, :size
    attr_accessor :value
    attr_writer "text", other, :"quoted"

    # Builds one.
    def initialize(name, size = default_size, *rest, key: fetch(:key), **opts, &block)
      @name = name
      @size = size
      Local = 1
    end

    def self.build(*args) = new(*args)

    def empty? = size.zero?

    def <=>(other)
      size <=> other.size
    end

    def [](index)
      items[index]
    end

    def name=(value)
      @name = value
    end

    def +(other); self.class.new(name, size + other.size); end

    def -@
      negate
    end

    private def hidden
      helper
    end

    private

    # Doc of a method after a bare word.
    def plain arg, other = 1
      arg
    end

    class << self
      # Inside the singleton class.
      def meta
        new
      end
      attr_reader :registry
    end

    class Deep::Er < ::Top::Level; end

    module Mixed; end
  end

  class Outer::Again
    def self.x; end
    def Outer.y; end
    def obj.z; end
  end

  module_function

  def helper(a)
    a
  end
end

class A::B::C
  D = 1
  def e
    def nested
    end
  end
end

Struct.new(:a, :b) do
  # In a block.
  def total
    a + b
  end
  CONST_IN_BLOCK = 2
end

def top_level(x)
  yield x if block_given?
end

if condition?
  # Not a doc: first statement after the condition.
  def in_if; end
  # A doc.
  def second_in_if; end
else
  # A doc here.
  def in_else; end
end

begin
  # Doc in begin.
  def in_begin; end
rescue LoadError

  # No doc after rescue with a class.
  module Fallback
  end
ensure
  # Doc in ensure.
  def in_ensure; end
end

case kind
when :a
  # No doc after when.
  def in_when; end
end

x = 1 # trailing
# Doc after a trailing comment.
def after_trailing; end

=begin
A block comment.
=end
def after_block_comment
end

a, b = 1, 2
MULTI, PLE = 1, 2
Scoped::CONST = 3
VALUE ||= compute
OTHER = if x then 1 else 2 end
last = FINAL = 4
get "/top" do
end
post("/items/:id") { }
put '/x', to: "y#z"
delete "relative"
patch "/a b"
get path
app.get "/with/receiver"
Net::HTTP.get("http://example.com/api/users")
HTTParty.post "https://example.com/v1/things", body: {}
conn.get("/users/#{id}")
client.call("/pkg.Service/Method")
