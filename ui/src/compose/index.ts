// The composer (design spec 8.4): the one form the UI writes with. Hosts mount
// `Composer` with a `ComposeRequest` from the provenance module; it opens its own write
// session, appends one `#stated` observation as the signed-in person, and reports back
// through `onDone` (the `note_append` answer, at `detailed`) or `onCancel`.

export { Composer } from './Composer';
export { appendArgs, checkDraft, initialDraft, previewLine, type Draft } from './draft';
export { clientTransport, WriteTransportContext, type WriteTransport } from './transport';
