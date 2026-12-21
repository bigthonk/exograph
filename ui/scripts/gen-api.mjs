#!/usr/bin/env node
// Writes src/api/generated.ts, the TypeScript types of the API, from the two contract
// files it rests on:
//
//   docs/contract/tools-v2.json   the arguments of each tool (its input schema)
//   docs/contract/api-v1.json     the routes, the answer of each, the error body
//
// `node scripts/gen-api.mjs --check` writes nothing and fails when the committed file
// is not what the contract gives; `npm run lint` runs it, so the client cannot drift
// from the contract unnoticed. The server is held to the same contract by the Rust
// test tests/ui_api_contract.rs, which checks real answers against api-v1.json.
//
// The part of JSON Schema handled is the part those files use: $ref, anyOf, oneOf,
// const, enum, type (one or a list), properties, required, additionalProperties,
// items and prefixItems. Validation keywords (minimum, pattern, ...) say nothing about
// a type and are left out. Any other keyword that shapes a type fails the run.

import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import * as prettier from 'prettier';

/** @typedef {any} Schema A JSON Schema, as parsed. */
/** @typedef {(ref: string, where: string) => string} RefName */

const here = dirname(fileURLToPath(import.meta.url));
const ui = join(here, '..');
const contractDir = join(ui, '..', 'docs', 'contract');
const target = join(ui, 'src', 'api', 'generated.ts');

const toolsV2 = JSON.parse(readFileSync(join(contractDir, 'tools-v2.json'), 'utf8'));
const apiV1 = JSON.parse(readFileSync(join(contractDir, 'api-v1.json'), 'utf8'));

const SHAPING = new Set([
  '$ref',
  'anyOf',
  'oneOf',
  'const',
  'enum',
  'type',
  'properties',
  'required',
  'additionalProperties',
  'items',
  'prefixItems',
]);
const IGNORED = new Set([
  '$schema',
  '$comment',
  'description',
  'default',
  'minimum',
  'maximum',
  'minLength',
  'maxLength',
  'minItems',
  'maxItems',
  'uniqueItems',
  'minProperties',
  'pattern',
  'format',
  'examples',
  'title',
]);

/** @param {string} name */
const pascal = (name) =>
  name
    .split(/[_\-\s]+/)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join('');

/** @param {unknown} text @param {string} [indent] */
const comment = (text, indent = '') =>
  text ? `${indent}/** ${String(text).replaceAll('*/', '*\\/')} */\n` : '';

/** @param {unknown} value */
const literal = (value) => JSON.stringify(value);

/** @param {string} name */
const key = (name) => (/^[A-Za-z_$][A-Za-z0-9_$]*$/.test(name) ? name : literal(name));

/**
 * The TypeScript type of `schema`. `refName` maps a `$ref` to a type name; `answer`
 * says the schema is of an answer, whose every object may carry `cut: true`
 * (contract 3.2).
 *
 * @param {Schema} schema
 * @param {RefName} refName
 * @param {boolean} answer
 * @param {string} where
 * @returns {string}
 */
function typeOf(schema, refName, answer, where) {
  if (schema === true) return 'unknown';
  if (schema === false) return 'never';
  for (const k of Object.keys(schema)) {
    if (!SHAPING.has(k) && !IGNORED.has(k) && !k.startsWith('x-')) {
      throw new Error(`${where}: the generator does not know keyword ${k}`);
    }
  }
  if (schema.$ref) return refName(schema.$ref, where);
  const options = schema.anyOf ?? schema.oneOf;
  if (options) {
    return options
      .map((/** @type {Schema} */ o, /** @type {number} */ i) =>
        typeOf(o, refName, answer, `${where}/${i}`),
      )
      .join(' | ');
  }
  if ('const' in schema) return literal(schema.const);
  if (schema.enum) return schema.enum.map(literal).join(' | ');
  const types = Array.isArray(schema.type) ? schema.type : schema.type ? [schema.type] : [];
  if (types.length === 0 && schema.properties) types.push('object');
  if (types.length === 0) return 'unknown';
  return types
    .map((/** @type {string} */ t) => {
      switch (t) {
        case 'string':
          return 'string';
        case 'integer':
        case 'number':
          return 'number';
        case 'boolean':
          return 'boolean';
        case 'null':
          return 'null';
        case 'array':
          if (
            !schema.prefixItems &&
            schema.items &&
            Number.isInteger(schema.minItems) &&
            schema.minItems === schema.maxItems &&
            schema.minItems <= 4
          ) {
            // A list of exactly n items, such as [first, last], is a tuple.
            const item = typeOf(schema.items, refName, answer, `${where}/items`);
            return `[${Array(schema.minItems).fill(item).join(', ')}]`;
          }
          if (schema.prefixItems) {
            return `[${schema.prefixItems
              .map((/** @type {Schema} */ p, /** @type {number} */ i) =>
                typeOf(p, refName, answer, `${where}/prefixItems/${i}`),
              )
              .join(', ')}]`;
          }
          return `Array<${schema.items ? typeOf(schema.items, refName, answer, `${where}/items`) : 'unknown'}>`;
        case 'object':
          return objectType(schema, refName, answer, where);
        default:
          throw new Error(`${where}: unknown type ${t}`);
      }
    })
    .join(' | ');
}

/**
 * @param {Schema} schema
 * @param {RefName} refName
 * @param {boolean} answer
 * @param {string} where
 * @returns {string}
 */
function objectType(schema, refName, answer, where) {
  const props = schema.properties ?? {};
  const required = new Set(schema.required ?? []);
  const lines = [];
  for (const [name, inner] of Object.entries(props)) {
    // An argument with a default may be left out; the server fills it in.
    const optional = !required.has(name);
    lines.push(
      `${comment(inner.description, '  ')}  ${key(name)}${optional ? '?' : ''}: ${typeOf(inner, refName, answer, `${where}/${name}`)};`,
    );
  }
  if (answer && Object.keys(props).length > 0 && !('cut' in props)) {
    lines.push('  /** The server shortened this object to the byte cap (contract 3.2). */');
    lines.push('  cut?: true;');
  }
  const extra = schema.additionalProperties;
  if (extra && typeof extra === 'object') {
    lines.push(`  [key: string]: ${typeOf(extra, refName, answer, `${where}/*`)};`);
  } else if (Object.keys(props).length === 0) {
    // No property: any object, or, closed, only the empty one ({} in TypeScript would be
    // any value but null and undefined).
    return extra === false ? 'Record<string, never>' : 'Record<string, unknown>';
  }
  return `{\n${lines.join('\n')}\n}`;
}

// ---- the arguments (tools-v2.json) ----

/** @param {string} name */
const argName = (name) => `Arg${pascal(name)}`;
/** @type {RefName} */
const argRef = (ref, where) => {
  const m = /^#\/\$defs\/(.+)$/.exec(ref);
  if (!m) throw new Error(`${where}: unexpected $ref ${ref}`);
  return argName(m[1]);
};

// ---- the answers (api-v1.json) ----

/** @type {RefName} */
const answerRef = (ref, where) => {
  const m = /^#\/\$defs\/(.+)$/.exec(ref);
  if (!m) throw new Error(`${where}: unexpected $ref ${ref}`);
  if (!(m[1] in apiV1.$defs)) throw new Error(`${where}: ${ref} names nothing`);
  return m[1];
};

const out = [];
out.push(`// Generated by scripts/gen-api.mjs from docs/contract/tools-v2.json and
// docs/contract/api-v1.json. Do not edit: change the contract, then run
// \`npm run gen:api\`. \`npm run lint\` fails when this file and the contract differ.

/** The version of docs/contract/api-v1.json these types are of. */
export const API_VERSION = ${literal(apiV1.version)};
`);

out.push('// ---- arguments: the input schemas of tools-v2.json ----\n');
for (const [name, schema] of Object.entries(toolsV2.$defs)) {
  out.push(
    `${comment(schema.description)}export type ${argName(name)} = ${typeOf(schema, argRef, false, `tools-v2/$defs/${name}`)};\n`,
  );
}
const tools = Object.keys(apiV1.routes).filter((r) => apiV1.routes[r].tool);
for (const tool of tools) {
  const route = apiV1.routes[tool];
  const m = /^tools-v2\.json#\/tools\/([a-z_]+)\/inputSchema$/.exec(route.request.$ref);
  if (!m || m[1] !== tool) throw new Error(`route ${tool}: request ${route.request.$ref}`);
  const schema = toolsV2.tools[tool].inputSchema;
  const description = toolsV2.tools[tool].description?.split('\n')[0];
  out.push(
    `${comment(description)}export type ${pascal(tool)}Args = ${typeOf(schema, argRef, false, `tools-v2/tools/${tool}`)};\n`,
  );
}

// The read routes: GET with the parameters of their `query` type in the query string.
const reads = Object.keys(apiV1.routes).filter((r) => apiV1.routes[r].query);
const queryTypes = new Set(
  reads.map((r) => answerRef(apiV1.routes[r].query.$ref, `route ${r} query`)),
);
// POST routes that are not tools: a JSON body, answered with a contract type.
const posts = Object.keys(apiV1.routes).filter(
  (r) =>
    apiV1.routes[r].method === 'POST' &&
    !apiV1.routes[r].tool &&
    String(apiV1.routes[r].path).startsWith('/api/review/'),
);
const requestTypes = new Set(
  posts.map((r) => answerRef(apiV1.routes[r].request.$ref, `route ${r} request`)),
);

out.push('// ---- answers: the $defs of api-v1.json ----\n');
for (const [name, schema] of Object.entries(apiV1.$defs)) {
  // A query is sent, never answered, so it carries no `cut`.
  const answer = name !== 'ErrorCode' && !queryTypes.has(name) && !requestTypes.has(name);
  out.push(
    `${comment(schema.description)}export type ${name} = ${typeOf(schema, answerRef, answer, `api-v1/$defs/${name}`)};\n`,
  );
}

out.push('// ---- routes ----\n');
out.push(
  `/** The eight tools, each served at POST /api/<tool>. */\nexport const TOOLS = ${literal(tools)} as const;\n`,
);
out.push('/** One of the eight tools. */\nexport type ToolName = (typeof TOOLS)[number];\n');
out.push('/** The arguments of each tool. */\nexport interface ToolArgs {');
for (const tool of tools) out.push(`  ${tool}: ${pascal(tool)}Args;`);
out.push('}\n');
out.push('/** The answer of each tool. */\nexport interface ToolResult {');
for (const tool of tools)
  out.push(`  ${tool}: ${answerRef(apiV1.routes[tool].response.$ref, tool)};`);
out.push('}\n');
out.push(
  `/** The read routes of the views, each served at GET /api/<route> with its query in the query string. */\nexport const GET_ROUTES = ${literal(reads)} as const;\n`,
);
out.push(
  '/** One of the read routes. */\nexport type GetRouteName = (typeof GET_ROUTES)[number];\n',
);
out.push('/** The query of each read route. */\nexport interface GetQuery {');
for (const r of reads) out.push(`  ${r}: ${answerRef(apiV1.routes[r].query.$ref, r)};`);
out.push('}\n');
out.push('/** The answer of each read route. */\nexport interface GetResult {');
for (const r of reads) out.push(`  ${r}: ${answerRef(apiV1.routes[r].response.$ref, r)};`);
out.push('}\n');
out.push(
  `/** The write routes of the review inbox, each served at POST with a JSON body. */\nexport const POST_ROUTES = ${literal(posts)} as const;\n`,
);
out.push(
  '/** One of the review inbox write routes. */\nexport type PostRouteName = (typeof POST_ROUTES)[number];\n',
);
out.push('/** The body of each review inbox write route. */\nexport interface PostRequest {');
for (const r of posts) out.push(`  ${r}: ${answerRef(apiV1.routes[r].request.$ref, r)};`);
out.push('}\n');
out.push('/** The answer of each review inbox write route. */\nexport interface PostResult {');
for (const r of posts) out.push(`  ${r}: ${answerRef(apiV1.routes[r].response.$ref, r)};`);
out.push('}\n');
out.push(
  `/** The path of each route. */\nexport const ROUTES = ${literal(
    Object.fromEntries(Object.entries(apiV1.routes).map(([n, r]) => [n, r.path])),
  )} as const;\n`,
);
out.push(
  `/** The HTTP status the server gives each error code. */\nexport const ERROR_STATUS = ${literal(apiV1.errors.status)} as const satisfies Record<ErrorCode, number>;\n`,
);

const text = await prettier.format(out.join('\n'), {
  ...(await prettier.resolveConfig(target)),
  filepath: target,
});

if (process.argv.includes('--check')) {
  let current = '';
  try {
    current = readFileSync(target, 'utf8');
  } catch {
    // Missing counts as different.
  }
  if (current !== text) {
    console.error(
      'src/api/generated.ts differs from what docs/contract/ gives: run `npm run gen:api` and commit it.',
    );
    process.exit(1);
  }
  console.log('src/api/generated.ts matches the contract.');
} else {
  writeFileSync(target, text);
  console.log(`wrote ${target}`);
}
