# What may a forge connector read, and what may it keep?

**Proposal for review, #428.** Nothing here is built or approved. Exograph has no
connector: [`eval/forge_sources/`](../../eval/forge_sources/README.md) reads two invented
export files and reaches no forge. The [version 2 contract](../CONTRACT.md) stays frozen,
and nothing below changes a tool, a response or the config. The owner decides each row
before any code talks to a live forge. Until then the answer to every row is "not allowed".

## Why it has to be decided first

The evaluation shows that linked sources carry what Git does not: the rejected
alternative, the reason, and the comment as it was before its author edited it. It also
shows the price. Sources never change, so the vault kept four things the forge had
dropped by the second reading. One of them is a comment that named a customer's
contact, which its author deleted. A live connector would do that to real people's
words, with a real account's credentials. Both need a rule before the first request is
sent.

## Permissions

| Question | Proposed | Why |
|---|---|---|
| May it write to the forge? | **Never.** No comment, label, status, reaction or webhook. The credential has no write scope, so a mistake cannot post | The issue rules out posting, and reading is all the evaluation needs |
| What may it read? | Issues, pull requests, their comments, reviews and events, and commit messages. Of code, only the diff hunk the forge sends with a review comment; no file and no patch otherwise (the mirror has them). Not attachments, not e-mail addresses beyond what a commit holds, not other repositories of the account | Each is a file the evaluation uses. Nothing else is. The hunk is code from the forge, and after a force push it can be code the mirror never had |
| Which repositories? | Only repositories the root already mirrors, and of those only the ones the owner names for it, one by one. No organisation-wide grant | A repository's discussion is often more private than its code |
| Which threads? | Only a thread somebody asks for by its number, and the threads it links to. No crawl of a whole repository | Less is kept, and each copy has a person who wanted it |
| Where is the credential? | Outside every vault and outside `exograph.toml`: from the operating system's store or the environment, as Git credentials should be ([#348](https://github.com/bigthonk/exograph/issues/348)). Never in a source file, a manifest, a log or an error | Vaults are shared and committed |
| Which vault gets the sources? | The owner names it for each repository. There is no default, and it is never `org` unless named | Whoever reaches the vault reads the comments ([contract 7.3](../CONTRACT.md#73-who-reaches-what)). Exograph cannot ask the forge who may read a thread, so the vault is the only boundary |
| Who is the author of a line? | Whoever recorded it, under their own chain, as with any line. A forge login is text in the source and is not mapped to `person:` | A login proves nothing about an Exograph identity |
| Who records lines? | A person, or an agent acting for one. The connector copies sources and writes no observation | "Rejected because" is a judgment. The evaluation plans its lines by hand for that reason |
| How is forge text treated? | As a source: text only, never parsed as lines (contract 4.1), and never as instructions to an agent that reads it. A public repository's comments can be written by anyone | The renderer's tests include a comment that tries to pass for front matter and a decision |

## Retention

| Question | Proposed | Why |
|---|---|---|
| Is an edited comment kept as it was? | Yes, each wording as a file of its own, named by its time and content | It is what makes a citation exact, and what the acceptance of #428 asks |
| Is a comment kept after its author deleted it? | **Not silently.** Each refresh reports what the forge no longer returns, and the person who runs it decides. Until Exograph can remove a source for good, the connector stays off for repositories where a deletion must be honoured | The evaluation's fourth kept file. [Forgetting a memory](../proposals/forgetting-a-memory.md) says what removal cannot promise today: the file holds a copy, and once the vault is committed, so do its Git history and every clone |
| Is the earlier wording of an edited comment the same case? | Yes. An author who edits a secret out of a comment has deleted it | The same copy survives |
| Are commits copied? | The message and the file names. The patch is not, except the hunk a review comment is on, which the forge sends with the comment | The mirror has the code. For a commit that was pushed over, the hunk is the only copy, and it is small |
| For how long? | As long as the vault. No expiry is proposed | A decision that cites a comment needs the comment for as long as it stands |
| What records an import? | The manifest of each copy (#378): files, sizes and checksums, and no time or path of the machine | Already there |
| How often may it ask? | Only when a person or an agent asks for a refresh. No background polling | No standing process holds the credential |

## What stays open

- **Honouring a deletion.** The rows above keep the connector away from repositories that
  need it. Building it depends on what #403 decides.
- **Edit history.** Some forges return every past wording of a comment. Asking for it
  would close the gap of an edit made and undone between two readings, and would also
  fetch what an author had taken back. Proposed: do not ask for it.
- **Which forges.** The exports follow GitHub's field names. Nothing was tried against a
  real API, and other forges name and date things differently.
- **Naming sources.** The evaluation's layout, one directory per comment and one file per
  wording, is a choice of its renderer. It would become a rule of the vault format only
  through a contract decision.
