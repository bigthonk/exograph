// The answer of GET /api/graph (design spec, section 16), from the generated contract
// types, with names for the parts the atlas passes around.

import type { Graph } from '../api/generated';

export type { Graph, GraphEdge, GraphNote, GraphQuery } from '../api/generated';

/** One vault of an answer: its count, and on a vault's pages its notes by folder. */
export type GraphVault = Graph['vaults'][number];

/** The notes of a page under one top folder ("" for the vault's top). */
export type GraphFolder = NonNullable<GraphVault['folders']>[number];
