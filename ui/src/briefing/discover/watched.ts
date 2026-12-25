import type { ApiClient } from '../../api/client';
import { isRefused } from './useAccess';

/**
 * The same client, that tells of every refused read. The parts of the panel each take a
 * refusal in their own way, and some in silence; what it says about the access of the
 * whole panel must not depend on that, nor on which of several failures came first.
 */
export function watched(api: ApiClient, onRefused: () => void): ApiClient {
  const watch = <T>(answer: Promise<T>): Promise<T> => {
    answer.catch((error: unknown) => {
      if (isRefused(error)) onRefused();
    });
    return answer;
  };
  return {
    ...api,
    call: (tool, args, options) => watch(api.call(tool, args, options)),
    get: (route, query, options) => watch(api.get(route, query, options)),
  };
}
