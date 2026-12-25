// The Atlas's idle motion (issue 680): opt in, and still whenever anybody does anything.
// README.md here says how to mount it and what it promises.

export { AmbientCanvas, type AmbientHandle, type AmbientProps } from './AmbientCanvas';
export { breathOf, fitCanvas, IDLE_MS, type AmbientInputs } from './layer';
export { paintBreath } from './breath';
export { engineView, type AmbientView } from './view';
