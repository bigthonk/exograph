import React, { type ReactNode } from "react";

interface Row { id: string; cells: Cell[] }
type Props<T> = { rows: T[]; render: (row: T) => ReactNode };

const identity = <T,>(value: T): T => value;
const bounded = <T extends Row>(row: T) => row.id;
const pick = <const T,>(value: T) => value;

export function Grid<T extends Row>({ rows, render }: Props<T>): JSX.Element {
  const [open, setOpen] = React.useState<boolean>(false);
  const ref = useRef<HTMLDivElement | null>(null);
  const total = rows.length < 10 ? rows.length : 10;
  return (
    <DataGrid<T, Cell>
      ref={ref}
      rows={rows as T[]}
      onToggle={(next: boolean) => setOpen(next)}
      label={`rows: ${format<number>(total)}`}
    >
      {rows.map((row) => <Line key={row.id} {...row}>{render(row)}</Line>)}
      {open && <Ui.Panel<Row> title="a > b" />}
      <>text with ' and " and {"braces"}</>
    </DataGrid>
  );
}

class Shell extends React.Component<Props<Row>, State> {
  state: State = { n: 0 };
  render(): ReactNode {
    return <div className="shell">{this.props.rows.length > 0 ? <Grid<Row> {...this.props} /> : null}</div>;
  }
}

export default function App() {
  const cast = (value as unknown) as Row;
  return <Shell rows={[cast]} render={(r: Row) => <b>{r.id}</b>} />;
}
interface Call {
  <T>(x: T): T;
  new <U>(x: U): Call;
  m<V>(x: V): V;
}
type Fn = <T>(x: T) => T;
type Obj = { <W>(x: W): W };
class K {
  f = <T,>(x: T) => x;
  g<T>(x: T): T { return x }
}
function after(a: Fn) {}
