# Why I built this

I was frustrated with how AI memory works today.

**The memory built into Claude and ChatGPT is thin, and it is locked in.** Switch models
and the context goes with it, or the new model only half understands it. You can't take
it to another provider, or use two providers at once on the same work. The memory
belongs to the product, not to you, and the models themselves are changing every few
months. The thing that should last is the context.

**You can't tell your ideas from the AI's.** After a few months, an assistant's memory is
a blend of what you said, what it inferred, and what it got wrong. Nothing marks which
is which, so when a wrong idea gets in, it is hard to find and harder to unwind.

**Markdown memory is the right base, but on its own it falls short.** Most open memory
tools, and most "second brain" setups, come down to a folder of Markdown notes. That is
a good choice: it's readable, it lasts, and you own it. But a plain folder of notes
breaks down once AI writes to it:

- **No authorship per line.** A note mixes your words with the AI's paraphrase of them,
  and nothing says which line came from whom, or from which model.
- **Edits erase.** When an assistant "updates" a note, it rewrites it. Your original
  framing is gone, and git can tell you the file changed, but not which belief replaced
  which.
- **No sense of time.** An old fact and its replacement sit side by side, or the old one
  is silently overwritten. "What did we believe in June?" has no answer.
- **No evidence.** Nothing records what the AI had read when it wrote a line, so you
  can't check what an inference was based on.
- **Cut off from the code.** Notes name functions and files that get renamed or
  rewritten, and nothing notices when the code under a note changes.
- **Costly to read.** The assistant either reads whole files, which costs tokens, or
  searches by similarity, which is fuzzy. Neither gives an exact answer to "who decided
  this, and when?"
- **All or nothing.** It's one folder: share it and you share everything.

**A second brain now has three users.** An Obsidian-style second brain only had to work
for you. The memory we are building now is a mix of our ideas, the models' reasoning and
our codebases, so it has to work for three readers:

- **You,** as plain notes you can read and own, and add to through the server (editing
  by hand is a [known limit](GUIDE.md#writing-as-a-person));
- **an AI,** as exact, cheap answers with their sources;
- **the deterministic software you're building with it,** as code, history and links it
  can check, rebuilt identically every time.

Exograph is my attempt at all three.

## Where it is going: from one person to an organisation

It started as memory for one person. The natural next step, and where the work is now,
is memory for a whole organisation.

The intelligence of a company is not in any one model. It is in how its people and
agents work together, and that needs a shared memory to run on. That shared memory has
to know who wrote what, keep private things private, let a person's assistant see only
what that person may see, and hold both the code and what people have learned about it
([VISION.md](VISION.md)).

What already works for this:
- **Vaults per scope:** one for the organisation, each team, each person and each agent.
- **Identity chains:** "Alice's assistant, acting for Alice".
- **Access** that follows from both.
- **A hosted mode,** in preview, where many people and agents connect to one server, each
  with their own credential.
