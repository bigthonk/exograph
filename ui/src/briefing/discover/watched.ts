import type { ApiClient } from '../../api/client';
import { isRefused, type Access } from './useAccess';

/**
 * The same client, that tells of every refused read, and gives no answer while a refusal is
 * looked into. The parts of the panel each take a refusal in their own way, and some in
 * silence; what it says about the access of the whole panel must not depend on that, nor on
 * which of several failures came first. And behind a panel that nobody sees, none of them
 * goes on: a line that was never seen must not become the line of the day.
 */
export function watched(
  api: ApiClient,
  { onRefused, settled }: Pick<Access, 'onRefused' | 'settled'>,
): ApiClient {
  const watch = async <T>(asked: Promise<T>): Promise<T> => {
    try {
      const answer = await asked;
      await settled();
      return answer;
    } catch (error) {
      if (isRefused(error)) onRefused();
      await settled();
      throw error;
    }
  };
  return {
    ...api,
    call: (tool, args, options) => watch(api.call(tool, args, options)),
    get: (route, query, options) => watch(api.get(route, query, options)),
  };
}
