// The ambient display for a second monitor (issue 694). README.md beside this file says
// how to mount it, what it keeps private and what it cannot do.

export { AmbientDisplay, type AmbientDisplayProps } from './AmbientDisplay';
export { activityFromPulse, frameFromScene } from './from-atlas';
export { renderWallpaper, type WallpaperOptions } from './wallpaper';
export type {
  DisplayActivity,
  DisplayFrame,
  DisplayLink,
  DisplayNode,
  DisplaySink,
  DisplaySound,
  PrivateSource,
} from './types';
