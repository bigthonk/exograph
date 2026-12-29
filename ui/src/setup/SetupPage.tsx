import { useState } from 'react';
import { useSearchParams } from 'react-router';

import { useReadySession } from '../app/session-context';
import { Page } from '../components/Page';
import { ConnectionTest } from './ConnectionTest';
import { IdentityCheck } from './IdentityCheck';
import { SharedCheck } from './SharedCheck';

const SELECT = 'min-h-9 max-w-full rounded-md border border-line-control bg-surface-2 px-3 text-md';
const CODE = 'block rounded-md bg-surface-2 p-3 font-mono text-mono';
const platforms = ['Linux', 'macOS', 'Windows', 'Other'];

const clients = [
  { id: 'codex', label: 'Codex', command: 'codex', version: '0.179.0' },
  { id: 'claude-code', label: 'Claude Code', command: 'claude', version: '2.1.354' },
  { id: 'cursor', label: 'Cursor', file: '.cursor/mcp.json' },
  {
    id: 'claude-desktop',
    label: 'Claude Desktop',
    file: 'Library/Application Support/Claude/claude_desktop_config.json',
  },
] as const;
type Client = (typeof clients)[number];

const UNAVAILABLE = 'Unverified · setup unavailable';

function support(client: Client, os: string) {
  if (os !== 'Linux' && os !== 'macOS') return UNAVAILABLE;
  if ('command' in client) return os === 'Linux' ? `Tested · ${client.version}` : 'Unverified';
  if (client.id === 'claude-desktop' && os === 'Linux') return UNAVAILABLE;
  return 'Manual';
}

function AddClient({ client, person }: { client: Client; person: string }) {
  const cli = 'command' in client;
  return (
    <>
      {cli ? (
        <>
          <p>
            From the directory containing this root’s <code>exograph.toml</code>, register only{' '}
            {client.label}. If <code>exograph</code> on your PATH differs from the binary that
            started this UI, substitute that binary’s absolute path.
          </p>
          <code className={CODE}>
            test -f exograph.toml &amp;&amp; exograph init --root "$PWD" --name {person} --client{' '}
            {client.id}
          </code>
          <p>
            No output means the directory lacks exograph.toml. Check the root before retrying. If
            this build cannot start another program, check again for an existing entry. Only if
            still absent, prefix the command under “To add it by hand” for {client.label} with
            <code>
              {' '}
              {client.command} mcp add {client.id === 'claude-code' ? '--scope user ' : ''}exograph
              --
            </code>
            . Confirm it names agent:{client.id}. Stop on any other error.
          </p>
        </>
      ) : (
        <>
          <p>
            Quit {client.label} and back up the file in your home directory at{' '}
            <code>{client.file}</code>. In that file, add only this entry inside
            <code> mcpServers</code>, keeping other entries. Replace both paths with absolute paths.
            If the file is new, wrap the entry in <code>{'{"mcpServers": { … }}'}</code>.
          </p>
          <code className={CODE}>
            "exograph":{' '}
            {JSON.stringify({
              command: '/path/to/exograph',
              args: [
                'serve',
                '--root',
                '/path/to/root',
                '--as',
                `agent:${client.id}`,
                '--for',
                `person:${person}`,
              ],
            })}
          </code>
        </>
      )}
      <p>Restart {client.label} and check the entry again before testing.</p>
    </>
  );
}

function Undo({ client }: { client: Client }) {
  const cli = 'command' in client;
  return (
    <details>
      <summary className="cursor-pointer font-medium text-accent">Undo this registration</summary>
      <p>
        Only undo an entry you added here. Confirm the root, agent and person still match in the
        same profile and scope.
        {cli
          ? ' Run the following command.'
          : ' Remove only the exograph entry from mcpServers in the same file.'}{' '}
        Restart the client. Your notes stay on disk.
      </p>
      {cli ? (
        <code className={CODE}>
          {client.command} mcp remove {client.id === 'claude-code' ? '--scope user ' : ''}exograph
        </code>
      ) : null}
    </details>
  );
}

function Registration({
  client,
  os,
  person,
  hasSharedVault,
}: {
  client: Client;
  os: string;
  person: string;
  hasSharedVault: boolean;
}) {
  const [entry, setEntry] = useState('');
  const level = support(client, os);
  const agent = `agent:${client.id}`;
  if (level === UNAVAILABLE) {
    return (
      <>
        {os === 'Linux' ? (
          <p>Setup has no supported steps for {client.label} on Linux. Choose another client.</p>
        ) : (
          <p>This checklist supports Linux and macOS only.</p>
        )}
        <IdentityCheck />
      </>
    );
  }
  const ready = entry === 'new' || entry === 'matches';
  return (
    <>
      <section className="space-y-3 border-t border-line pt-5">
        <h2 className="text-lg">2. Check {client.label} before connecting</h2>
        {level === 'Unverified' ? (
          <p className="text-warning">These CLI steps have not been verified on {os}.</p>
        ) : null}
        {'command' in client ? (
          <>
            <p>
              In the project where you use {client.label}, inspect the MCP server. Only choose “no
              exograph entry” if the client explicitly says it has no such server.
            </p>
            <code className={CODE}>{client.command} mcp get exograph</code>
          </>
        ) : (
          <p>
            Manual setup. Check <code>{client.file}</code> in your home directory
            {client.id === 'cursor' ? ' and in the project directory' : ''} for{' '}
            <code>mcpServers.exograph</code>. If entries conflict, stop before testing.
          </p>
        )}
        <p>
          Compare the absolute <code>--root</code> with the directory you used to start this UI.
          Look for{' '}
          <code>
            --as {agent} --for person:{person}
          </code>
          . Leave any different entry alone.
          {client.id === 'codex' ? ' Codex can silently replace an existing server.' : null}
        </p>
        <label className="flex flex-wrap items-center gap-3">
          What did you find?
          <select
            className={SELECT}
            value={entry}
            onChange={(event) => {
              setEntry(event.target.value);
            }}
          >
            <option value="">Choose a result</option>
            <option value="new">Installed, no exograph entry</option>
            <option value="matches">This root and identity match</option>
            <option value="different">Different root, identity or unsure</option>
            <option value="missing">Client missing</option>
          </select>
        </label>
        {entry === 'missing' ? (
          <p>
            Install {client.label} first or choose another client. Leave your root and other clients
            as they are.
          </p>
        ) : null}
        {entry === 'different' ? (
          <p>
            Keep the existing server. Open the matching root with{' '}
            <code>exograph ui --root "/path/to/root" --open</code> or choose a client without that
            registration. If the identity differs, check the agent owner in exograph.toml.
          </p>
        ) : null}
        {entry === 'new' ? <AddClient client={client} person={person} /> : null}
        {entry === 'matches' ? (
          <p>Keep this entry. Restart the client if you just added it.</p>
        ) : null}
        {ready ? <Undo client={client} /> : null}
      </section>
      {ready ? (
        <>
          <ConnectionTest person={person} agent={agent} />
          <SharedCheck
            key={entry}
            writer={agent}
            readers={clients.filter((item) => item !== client && support(item, os) !== UNAVAILABLE)}
          />
        </>
      ) : null}
      <IdentityCheck hasSharedCheck={ready && hasSharedVault} />
    </>
  );
}

export default function SetupPage() {
  const { mode, caller, vaults } = useReadySession();
  // Back restores the picker. Always ask again before showing registration commands.
  const [params, setParams] = useSearchParams();
  const os = platforms.find((platform) => platform === params.get('os')) ?? '';
  const client = clients.find((item) => item.id === params.get('client'));
  const person = /^person:([a-z0-9][a-zA-Z0-9-]*)$/.exec(caller.actor)?.[1];
  const hasSharedVault = vaults.read.some(
    (v) => (v === 'org' || /^team\/[a-z0-9][a-zA-Z0-9-]*$/.test(v)) && vaults.write.includes(v),
  );
  return (
    <Page title="Setup" description="Connect one assistant and check what it saved.">
      <div className="max-w-3xl space-y-5 rounded-lg border border-line bg-surface p-5 text-md wrap-anywhere shadow-sm">
        {mode === 'hosted' ? (
          <>
            <p>
              This checklist connects a local root. For a shared server ask its owner for the MCP
              endpoint and your own credential. Keep this tab’s token private.
            </p>
            <IdentityCheck />
          </>
        ) : !person ||
          !vaults.read.includes(`person/${person}`) ||
          !vaults.write.includes(`person/${person}`) ? (
          <>
            <p>
              Open the local UI as a person who can read and write their personal vault to test a
              connection.
            </p>
            <IdentityCheck />
          </>
        ) : (
          <>
            <section className="space-y-3">
              <h2 className="text-lg">1. Choose one assistant</h2>
              <p>
                You’re {caller.actor}. Use the directory you passed to{' '}
                <code>exograph ui --root</code>. If you omitted it, check <code>EXOGRAPH_ROOT</code>
                , then the exograph folder in your home directory. This page cannot see local paths
                or installed apps.
              </p>
              <label className="flex flex-wrap items-center gap-3">
                Operating system
                <select
                  className={SELECT}
                  value={os}
                  onChange={(event) => {
                    const platform = event.target.value;
                    setParams(
                      platform ? { os: platform, ...(client && { client: client.id }) } : {},
                      { replace: true },
                    );
                  }}
                >
                  <option value="">Choose your platform</option>
                  {platforms.map((name) => (
                    <option key={name}>{name}</option>
                  ))}
                </select>
              </label>
              {os ? (
                <fieldset className="grid gap-2 sm:grid-cols-2">
                  <legend className="sr-only">Assistant</legend>
                  {clients.map((item) => (
                    <label
                      key={item.id}
                      className="flex cursor-pointer items-center gap-3 rounded-md border border-line-control p-3 has-checked:border-accent has-checked:bg-accent-soft"
                    >
                      <input
                        type="radio"
                        name="assistant"
                        checked={client === item}
                        onChange={() => {
                          setParams({ os, client: item.id }, { replace: true });
                        }}
                      />
                      <span className="flex flex-col font-medium">
                        {item.label}
                        <span className="text-sm text-fg-muted">{support(item, os)}</span>
                      </span>
                    </label>
                  ))}
                </fieldset>
              ) : null}
            </section>
            {os && client ? (
              <Registration
                key={`${os}-${client.id}-${person}`}
                client={client}
                os={os}
                person={person}
                hasSharedVault={hasSharedVault}
              />
            ) : (
              <IdentityCheck />
            )}
          </>
        )}
      </div>
    </Page>
  );
}
