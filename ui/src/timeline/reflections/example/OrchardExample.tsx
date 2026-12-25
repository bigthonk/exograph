// How a page uses the module. Tests render it; nothing else imports it, so it is in no
// bundle. A page gives its own `read` answers, the day (`currentDay`) and its caller.

import { ReflectionCards, reflect } from '..';
import { ORCHARD_READS, ORCHARD_TODAY } from './orchard';

export function OrchardExample() {
  const reflections = reflect({ reads: ORCHARD_READS, today: ORCHARD_TODAY });
  return <ReflectionCards reflections={reflections} viewer="person:ada" />;
}
