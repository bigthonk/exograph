// The static option: the illustration as a PNG. It takes a size and colours, and no
// frame, so a private graph cannot be saved through it. An image of a real graph needs
// the export boundary of issue 691 first.

import { illustration } from './illustration';
import { compose, MAX_PIXELS, paintPicture, readInk, type Ink } from './paint';

export interface WallpaperOptions {
  /** In device pixels. A size over 4K is scaled down in proportion. */
  width: number;
  height: number;
  ink?: Ink;
}

export async function renderWallpaper({
  width,
  height,
  ink = readInk(),
}: WallpaperOptions): Promise<Blob> {
  if (!(width >= 1 && height >= 1)) throw new Error('A wallpaper needs a width and a height.');
  const shrink = Math.min(1, Math.sqrt(MAX_PIXELS / (width * height)));
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.floor(width * shrink));
  canvas.height = Math.max(1, Math.floor(height * shrink));
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('This browser cannot draw the wallpaper.');
  // Drawn as on a screen 1080 pixels high, so a line is as thick in proportion at any size.
  const scale = canvas.height / 1080;
  const view = { width: canvas.width / scale, height: 1080 };
  paintPicture(ctx, compose(illustration()), view, scale, ink);
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => {
      if (blob) resolve(blob);
      else reject(new Error('This browser could not make the image.'));
    }, 'image/png');
  });
}

/** Saves a wallpaper for this screen as a file. Nothing is sent anywhere. */
export async function saveWallpaper(): Promise<void> {
  const ratio = window.devicePixelRatio || 1;
  const blob = await renderWallpaper({
    width: Math.round((window.screen.width || 1920) * ratio),
    height: Math.round((window.screen.height || 1080) * ratio),
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = 'exograph-wallpaper.png';
  link.click();
  // The browser reads the address as the click is handled; a moment later it is spare.
  setTimeout(() => {
    URL.revokeObjectURL(url);
  }, 1000);
}
