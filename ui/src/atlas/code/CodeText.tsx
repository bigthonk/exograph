// A span of code with its line numbers, wrapped to the panel it is in, as a table so a
// screen reader can move by line (as the code reader's, src/provenance/CodeReader.tsx,
// which scrolls sideways instead).

export function CodeText({
  text,
  first,
  caption,
}: {
  text: string;
  first: number;
  caption: string;
}) {
  const lines = text.split('\n');
  if (lines.length > 1 && lines[lines.length - 1] === '') lines.pop();
  return (
    <div className="overflow-hidden rounded-md border border-line bg-surface-2">
      <table className="w-full table-fixed border-collapse font-mono text-mono">
        <caption className="sr-only">{caption}</caption>
        <colgroup>
          <col className="w-12" />
          <col />
        </colgroup>
        <tbody>
          {lines.map((line, i) => (
            <tr key={i}>
              <th
                scope="row"
                className="border-r border-line px-2 text-right align-top font-normal text-fg-subtle tabular-nums select-none"
              >
                {first + i}
              </th>
              <td className="px-2 break-words whitespace-pre-wrap text-fg">{line || ' '}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
