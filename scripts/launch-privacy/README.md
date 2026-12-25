# Check public launch assets for private data

`preflight.py` reads the files that are about to go public: the static sample, recordings,
screenshots and social previews. It fails on anything private it can recognise, and on
anything it can't read. Pictures and recordings also need [a person to look](#look-at-it-yourself).

It needs Python 3.9 or later and nothing else. It reads local files, makes no network
request, changes nothing and publishes nothing. It doesn't decide what the app may export
from a real memory. That is [issue 691](https://github.com/bigthonk/exograph/issues/691).

## Run it

From the repository root, try it on the invented [example](example/manifest.json):

```sh
python3 scripts/launch-privacy/preflight.py check scripts/launch-privacy/example/manifest.json scripts/launch-privacy/example/sample
```

It ends with exit status 3, because nobody has recorded a look at the example's drawing.

| Exit status | Meaning |
|---|---|
| 0 | Every check passed, and a person has cleared every picture and recording |
| 1 | A check failed, or an asset couldn't be read |
| 2 | The check couldn't run, for example because the manifest is not valid |
| 3 | Every check passed, and a person still has to look |

Only 0 clears the folder. For your own assets:

1. Put exactly the files to publish in one folder.
2. Write a [manifest](#the-manifest) for them. Keep it outside the folder.
3. Write a list of words that must not appear, one per line: your name and user name, your
   machines, your customers and projects. A line may hold several words. They are found across
   line breaks and inside longer words too. Keep the list outside the repository. The check can't
   know these words by itself, and says so when it gets no list.
4. Run `check` with that list.

   ```sh
   python3 scripts/launch-privacy/preflight.py check MANIFEST FOLDER --private-words WORDS
   ```

5. Fix what fails, then [look at the pictures and recordings](#look-at-it-yourself).

A line in the output names the file, the place and the rule. It never shows the value,
because logs are often public. If a file's own name breaks a rule, the name is withheld too.

## The manifest

The manifest lists what is allowed. Everything else fails. [The example](example/manifest.json)
has each part except a recording:

```json
"teaser.mp4": {"captions": ["teaser.vtt"], "thumbnails": ["poster.png"]}
```

| Field | What it holds |
|---|---|
| `version` | 1 |
| `identities` | The invented people, agents and teams, such as `person:mina`, with the names shown for each |
| `hosts` | The public hosts that a link may name. `github.com/bigthonk/exograph` allows only that part of the host. Reserved names such as `example.com` need no entry |
| `known_tokens` | Long random-looking values that are public, such as a commit id, each with the reason. This doesn't let a secret pass |
| `assets` | Every file in the folder, by its path in it |

A JSON asset has `fields`: the path of every field it may hold, and what may be in it.
`nodes[].label` is the label of each entry of the list `nodes`.

| Rule | Allows |
|---|---|
| `"text"` | Any text that passes the rules below |
| `"id"`, `"number"`, `"boolean"`, `"date"` | That kind of value. A date is written like 2026-12-24 |
| `"identity"` | An id or a name from `identities` |
| `["note", "agent"]` | One of these words |
| `{"identity_when": {"kind": ["person"]}}` | An identity if the field `kind` beside it is `person`, and any text otherwise |

## What it checks

| Assets | Checks |
|---|---|
| All | Each file is in the manifest and each entry is in the folder. No links to other files and no unknown kinds of file |
| Text in HTML, CSS, JavaScript, JSON, Markdown, plain text, SVG and WebVTT | Secrets, random-looking values, local paths, addresses with a token or a password, hosts that aren't listed, private host names, network addresses, email addresses, ids of people, agents and teams that aren't listed, invisible characters, inline data. HTML, URL and JavaScript escapes are undone first. CSS isn't checked for ids, because `agent:hover` is a selector |
| HTML and CSS | No unlisted `<meta>` tag and no `srcdoc`. Nothing in the markup loads from or sends to another host, and a style names no other host, not even in a comment |
| SVG | Only drawing elements. No comment, script, embedded picture, editor metadata or outside reference |
| PNG | No text, Exif, time, colour profile or unknown chunk, nothing after or behind the picture, no transparent pixels |
| MP4 | One H.264 picture track. No recording time, tags, sound or other track, no unknown box, no data outside the frames, no notes inside them, no frames that an edit hides |
| WebVTT | Captions only: no notes or styles, and only listed speakers. Tags other than speaker, bold, italic and underline fail |

GIF, JPEG, WebP and WebM files fail. Save a picture as PNG and a recording as MP4 instead.
FFmpeg drops most metadata and the sound with this command:

```sh
ffmpeg -i in.mov -map 0:v:0 -map_metadata -1 -map_chapters -1 -c:v libx264 -pix_fmt yuv420p -movflags +faststart out.mp4
```

### What it can't see

- **Pixels.** It doesn't read text or faces in a picture or a frame.
- **Ordinary prose.** A real name, a phone number or a customer's story in a sentence looks
  like any other text. Your list of words finds the ones you thought of.
- **What a page's script does when it runs.** Look at the network traffic yourself.
- **Other private-looking text.** The rules know the usual tokens, system folders and domain endings.
  They miss a path in an unusual place, and a value that a script puts together.
- **Data hidden on purpose** in pixel values, in compressed picture data or in padding.
- **Whether a listed person is invented.** The manifest says so, and whoever reviews the
  manifest confirms it.

## Look at it yourself

No automated check clears a picture or a recording. A person does, after `check` ends with
exit status 3. An assistant may prepare the files, but doesn't fill in this record.

Print an empty record. It holds the SHA-256 of each file:

```sh
python3 scripts/launch-privacy/preflight.py record MANIFEST FOLDER > review.json
```

Look at the files in that folder, not at the originals. Then set an item to `true` only if
you looked and found nothing private.

**For a recording**

- `frames`: Play it once at normal speed on a large screen. Then step through it frame by
  frame around every cut, transition, scroll and window change (`.` in VLC or mpv's next
  frame). Read every word on screen, including tabs, the address bar, the prompt, window
  titles, tooltips, menus, autocomplete, file dialogs and what shows for one frame only. Look
  at the first and last frame, the edges, and anything blurred. Blurred text can often be
  read, so cover it with a solid colour or record again.
- `captions`: Open the caption file in a text editor and read all of it, not only what the
  player shows. Read captions drawn into the picture too. Every name is invented.
- `thumbnails`: Open each poster and thumbnail at full size. They are often made from another
  moment or an older take. Check the still that a player picks when there is no poster.
- `real_activity`: Look for traces of real life around the demo: notifications, unread
  counts, calendar entries, chat, clocks, battery and network names, other windows, recent
  files, profile pictures, bookmarks. Look in shiny surfaces, glasses and dark screens for
  people, rooms and other monitors. Ask whether the times, places or numbers match something
  that really happened.
- `network`: Record in a new browser profile with a synthetic root, and keep the network panel
  open. Every request goes to the local demo server. No request carries a real token, cookie
  or account. Close the log, and don't publish it: a HAR file holds cookies and tokens.

**For a picture that is not a recording's thumbnail**

- `picture`: Open it at full size and read every word. Look at the edges, small print and
  anything blurred or covered. For an SVG, read the source too.
- `real_activity`: As above.

**For a page**, there is no item in the record. Before you publish one, open it from a local
server with the network panel open, use every control, and check that it asks only for files in
the folder. Do it once with a new profile, so that no extension or cookie changes the result.

Fill in `reviewer` and `date`, and run the check again:

```sh
python3 scripts/launch-privacy/preflight.py check MANIFEST FOLDER --private-words WORDS --review review.json
```

A change to the recording, its captions or its thumbnails makes the review void. The check
trusts the record: it can't tell who filled it in. Keep the record with the release notes or
the pull request, not in the public folder.

## Test it

```sh
python3 scripts/launch-privacy/preflight_test.py
```

The tests start from the clean example and the real [launch film](../../demo/launch/README.md),
plant one fault at a time, and expect the right refusal without the planted value in the output.
The planted secrets are made up while the tests run.
