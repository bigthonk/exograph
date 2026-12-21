import React from "react";
import { PriceView } from "./sample";

interface Props {
  sku: string;
}

export function QuoteCard({ sku }: Props): JSX.Element {
  const label = useLabel(sku);
  return (
    <Card title={label}>
      <PriceView sku={sku} />
      <span className="sku">{sku}</span>
    </Card>
  );
}

export const Empty = () => <Card.Body />;
