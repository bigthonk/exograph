// Shows the open form, with an invented operator and an endpoint on this machine:
//   node site/early-access/tests/preview.mjs
// or with the settings and the endpoint of a file, for the retry and deletion test of ../README.md:
//   node site/early-access/tests/preview.mjs /path/to/settings.mjs
// or as it is in the repository:
//   node site/early-access/tests/preview.mjs --closed
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { committed, example, faults, problems, startEndpoint, startSite } from './mock.mjs';

const [file] = process.argv.slice(2);
const settings = file === '--closed' ? committed : file
  ? (await import(pathToFileURL(resolve(file)).href)).settings
  : { ...example, endpoint: (await startEndpoint()).endpoint };
// One origin each time, so that an endpoint can be told to accept it.
const { origin } = await startSite(settings, undefined, 8758);
const page = `${origin}/early-access/`;
const { origin: allowed } = URL.canParse(settings.endpoint) ? new URL(settings.endpoint) : {};
const wrong = problems(settings, `connect-src ${allowed}`, page);
console.log(wrong.length ? `${page} is closed: ${wrong.join('; ')}.` : `${page} sends to ${settings.endpoint}.`);
if (!file) {
  console.log(`
The endpoint is a mock. It forgets everything when you stop it.
you@example.test is saved.
lost@example.test is saved, but the answer gets lost. Send it again to see the duplicate.
For each fault, use its name: ${Object.keys(faults).map(name => `${name}@example.test`).join(', ')}.`);
}
console.log('\nPress Ctrl-C to stop.');
