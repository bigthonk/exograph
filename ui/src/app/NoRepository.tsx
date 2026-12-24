import { useReadySession } from './session-context';

/**
 * What Status and the Atlas say when no repository is configured. The command writes a
 * whole `[[repo]]` table; with one that lacks its `url`, the server refuses every request.
 */
export function NoRepository() {
  const { mode } = useReadySession();
  if (mode === 'hosted') {
    return (
      <>
        No repository is configured. Whoever runs this server can add one there with{' '}
        <code className="text-mono whitespace-nowrap">exograph repo add</code> and a clone URL.
      </>
    );
  }
  return (
    <>
      No repository is configured. To add one, run{' '}
      <code className="text-mono whitespace-nowrap">exograph repo add .</code> inside it, or give
      the command a clone URL in place of the dot. If this memory is not in the default folder, add{' '}
      <code className="text-mono whitespace-nowrap">--root</code> and its folder.
    </>
  );
}
