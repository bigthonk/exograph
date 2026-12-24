import { describe, expect, it } from 'vitest';

import { repositoryNames } from './names';

const REMOTE = 'github.com/octocat/Hello-World';
const names = (...ids: string[]) => {
  const { of } = repositoryNames(ids);
  return ids.map(of);
};

describe('the name of a repository', () => {
  it('is its folder for one on this disk, and its id for any other', () => {
    expect(
      names('localhost/home/ada/work/clients/my-project', REMOTE, 'larkspur/tidepool', 'payments'),
    ).toEqual(['my-project', REMOTE, 'larkspur/tidepool', 'payments']);
  });

  it('has as much more of the path as tells it from another, and no more', () => {
    expect(
      names(
        'localhost/home/ada/work/app',
        'localhost/home/ada/play/app',
        'localhost/srv/play/app',
        'localhost/home/ada/other',
      ),
    ).toEqual(['work/app', 'ada/play/app', 'srv/play/app', 'other']);
  });

  it('is told from an id that reads the same, and from a path inside another', () => {
    expect(names('payments', 'localhost/srv/payments')).toEqual(['payments', 'srv/payments']);
    // The first path is the end of the second: nothing short of its id is its own.
    expect(names('localhost/a/app', 'localhost/x/a/app')).toEqual(['localhost/a/app', 'x/a/app']);
  });

  it('is never shared, whichever three repositories there are', () => {
    const parts = ['a', 'b', 'localhost'];
    const paths = parts.flatMap((x) => [
      x,
      ...parts.flatMap((y) => [`${x}/${y}`, ...parts.map((z) => `${x}/${y}/${z}`)]),
    ]);
    const all = [...new Set([...paths, ...paths.map((path) => `localhost/${path}`)])];
    const shared: string[][] = [];
    all.forEach((x, i) => {
      all.slice(i + 1).forEach((y, j) => {
        for (const z of all.slice(i + j + 2))
          if (new Set(names(x, y, z)).size < 3) shared.push([x, y, z]);
      });
    });
    expect(shared).toEqual([]);
  });

  it('is found for one that is not listed, and leaves the others theirs', () => {
    const { of } = repositoryNames(['localhost/home/ada/app']);
    expect(of('localhost/tmp/app')).toBe('tmp/app');
    expect(of('localhost/tmp/gone')).toBe('gone');
    expect(of(REMOTE)).toBe(REMOTE);
    expect(of('localhost/home/ada/app')).toBe('app');
  });

  it('takes the place of the id in front of a path, where the repository is known', () => {
    const { inPlace } = repositoryNames(['localhost/home/ada/app', 'localhost/home/ada']);
    expect(inPlace('localhost/home/ada/app/src/main.rs')).toBe('app/src/main.rs');
    expect(inPlace('localhost/home/ada/notes.txt')).toBe('ada/notes.txt');
    expect(inPlace('localhost/home/ada/app')).toBe('app');
    expect(inPlace('localhost/srv/app/src/main.rs')).toBe('localhost/srv/app/src/main.rs');
    expect(inPlace(`${REMOTE}/README`)).toBe(`${REMOTE}/README`);
  });
});
