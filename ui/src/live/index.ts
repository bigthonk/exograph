// Live + trace (design spec 8.6). The host mounts the drawer; the atlas overlay, once
// the atlas stream has merged, paints through the hook that stream exports.

export { LiveHost } from './LiveHost';
export { TraceDrawer } from './TraceDrawer';
export { createEventStream } from './stream';
export { createLiveSource, liveBackendServed } from './source';
export { fetchTracePage } from './trace';
export { createFixtureSource, FIXTURE_EVENTS, finishedCall } from './fixture';
export { useLiveTrace } from './useLiveTrace';
export type { LiveEvent, LiveSource, Place } from './types';
