// Changed positions and past predictions as cards (#688). `reflect` works out the cards
// from `read` answers and `ReflectionCards` shows them; README.md has an example and says
// what the cards claim and what they do not. No page mounts them yet.

export { reflect, type ReflectionInput, type Reflections } from './model';
export { ReflectionCards, type ReflectionCardsProps } from './ReflectionCards';
