import fmt, { quote, Money as Cents } from "./pricing";
import * as rates from "../lib/rates";
import type { Quote } from "@acme/pricing-client";
import "./polyfill";
export { convert } from "./convert";
export * from "./types";

/** A price in one currency. */
export interface Price<T> extends Base {
  sku: string;
  cents: number;
  total(units: number): number;
}

export type PriceMap = Map<string, Price<number>>;

export enum Tier {
  Free,
  Paid = 2,
}

declare function lookup(sku: string): Price<number>;
export function lookup(sku: number): Price<number>;
// The one that runs.
export function lookup(sku: any): Price<number> {
  return rates.find(String(sku));
}

export default class PriceView extends View<Props> implements Renderable, rates.Sink {
  private sku: string = "x";
  static shown = 0;
  onClick = async (event: Event): Promise<void> => {
    await fetch(`/v1/quotes/${this.sku}`);
  };

  constructor(private readonly api: ApiClient) {
    super();
  }

  render(): string {
    return fmt(quote(this.sku).cents);
  }

  protected get value(): Cents {
    return this.api.get<Cents>("/v1/value");
  }
}

abstract class Shape {
  abstract area(): number;
}

namespace Geometry {
  export function distance(a: Shape, b: Shape): number {
    return 0;
  }
}

export const double = (value: number): number => value * 2;
export const named = function inner(value: number) {
  return value;
};
let counter = 1,
  other = 2;
