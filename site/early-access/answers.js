// What an endpoint's answer means. The page and tests/check-endpoint.mjs both read it here.
const codes = { received: [200, 201], duplicate: [200, 409], invalid: [400, 422], unavailable: [429, 503] };

/** The word of an answer, or "unknown". It counts only when it is a word that comes with this HTTP
 *  status. A sign-in page or a proxy's error is no answer. */
export function understood(code, body) {
  try {
    const { status } = JSON.parse(body);
    return typeof status === 'string' && Object.hasOwn(codes, status) && codes[status].includes(code) ? status : 'unknown';
  } catch {
    return 'unknown';
  }
}
