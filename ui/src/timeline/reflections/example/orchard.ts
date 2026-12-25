// The invented orchard's notes as a real server answered them (capture.mjs).

import type { ReadResult } from '../../../api/generated';
import answers from './orchard.json';

export const ORCHARD_READS = answers.reads as unknown as ReadResult[];

/** The day the example is looked at: after the harvest, before November. */
export const ORCHARD_TODAY = '2026-10-20';
