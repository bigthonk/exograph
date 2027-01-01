# Exograph

Shared memory for people and AI agents. This archive contains the portable
Exograph binary with the browser UI, the project licence and third-party notices.

## Try it offline

On macOS or Linux, open a terminal in the extracted directory. You need Git.

```sh
./exograph --version
./exograph demo
```

The demo uses a temporary memory. Alice changes a launch date. A fresh
session finds the new answer and shows the original decision it replaced.
Run `./exograph demo --without-correction` to see what changes when the
second session has only the earlier evidence.

## Keep a memory

If upgrading, close connected assistants and back up your existing memory
before continuing. See the [upgrade guide](https://github.com/bigthonk/exograph/blob/main/docs/GUIDE.md#coming-from-010).

Move the executable to a permanent location before setup. Run these commands
from that directory. The first creates your memory and configures supported
assistants it finds. The second opens the local UI.

```sh
./exograph init
./exograph ui --open
```

Restart connected assistants. Local files are readable by programs running
as you. An assistant can send retrieved text to its provider. Keep secrets
out of your notes.

[Quickstart](https://exograph.ai/start/) · [Guide](https://github.com/bigthonk/exograph/blob/main/docs/GUIDE.md) · [Release notes](https://github.com/bigthonk/exograph/releases) · [Report a problem](https://github.com/bigthonk/exograph/issues)
