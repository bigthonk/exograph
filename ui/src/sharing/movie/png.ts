// A PNG with its pixels and nothing else. Browsers may add notes of their own to a picture
// (EXIF, text, a time, the display's colour profile), so only the parts that draw it stay.

const SIGNATURE = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
/** The parts that draw the picture, and the fixed ones that name standard colours. */
const KEPT = new Set(['IHDR', 'PLTE', 'tRNS', 'sRGB', 'gAMA', 'cHRM', 'IDAT', 'IEND']);

/** The PNG with those parts only, or null when the bytes are not a whole PNG. */
export function plainPng(bytes: Uint8Array<ArrayBuffer>): Blob | null {
  if (SIGNATURE.some((b, i) => bytes[i] !== b)) return null;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const parts = [bytes.subarray(0, 8)];
  let at = 8;
  while (at + 12 <= bytes.length) {
    const end = at + 12 + view.getUint32(at);
    if (end > bytes.length) return null;
    const type = String.fromCharCode(...bytes.subarray(at + 4, at + 8));
    if (KEPT.has(type)) parts.push(bytes.subarray(at, end));
    // Whatever stands after the end is not part of the picture.
    if (type === 'IEND') return new Blob(parts, { type: 'image/png' });
    at = end;
  }
  return null;
}
