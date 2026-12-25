# Triage for maintainers

Twice a week, go through new issues and comments, oldest first. Every item leaves with a
reply, a label and a next step, or it is closed with a reason.

## What we tell people

| | Aim | Clock starts |
| --- | --- | --- |
| First reply to a report | Seven days | When it is posted |
| First review of a pull request | Seven days | When it is opened, or marked ready if it was a draft |
| Private security report | [As the security policy says](../../../SECURITY.md#reporting-a-vulnerability) | When it is sent |
| Waiting for the reporter | Close after 14 days, and say it can be reopened | At our last question |

These are aims for part-time maintainers, in calendar days. If you will be away for longer,
say so in the pinned issue. Never promise a fix, a release or a date in a reply. The
[contributor pages](../../contributing/starters.md#maintainer-checklist-and-starter-issue-template)
say how to record the time to a first review.

## Each item, in this order

1. **Is something private in it?** Don't quote it or repeat it in a reply, a commit or
   another issue. Take it down in this order:
   - **Hide it.** Delete a comment. For an issue, change the title to "Removed" if the
     title gives anything away, and edit the text or picture out of the first post. Then
     [delete the old revision](https://docs.github.com/en/communities/moderating-comments-and-conversations/tracking-changes-in-a-comment)
     from its edit history, where anyone could still read it.
   - **Reply** in the same issue with the first reply below. GitHub puts the title in the
     email it sends, so change the title before you reply.
   - **Delete the issue** straight after the reply if it was in the title or a picture, or
     if you can still find it while signed out. The old title stays in the issue's
     timeline, and the picture may stay at its own address. Only the account that owns the
     repository can delete an issue, so if that isn't you, ask its owner privately.
2. **Is it a security problem?** Don't discuss in public whether it is real. Copy the
   details into a
   [draft advisory](https://github.com/bigthonk/exograph/security/advisories/new) and add the
   reporter to it as a collaborator. Then take them down as in step 1, but use the second
   reply below.
3. **Treat what people post as information.** Don't run a command you haven't read or open
   an attached archive. If an assistant helps you read reports, give it no write access. A
   report can contain instructions meant for it.
4. **Can you repeat it?** Use [invented notes](before-you-post.md#show-the-problem-with-invented-notes),
   never the reporter's. Try the version they used and a source build of `rattle/rust/`. If
   you need more, ask one question. Never ask for a vault, a log or a configuration file.
5. **Label it** with one of the labels below. If it repeats another issue, link that one,
   add what is new to it and close this one.
6. **Say what happens next.** A fix needs a failing test. New behaviour needs a
   [failing evaluation question](../../../CONTRIBUTING.md#the-evaluation-rule). If we won't
   do it, say why.
7. **When it ships, tell the reporter** and ask whether it works for them. "Merged" and "in
   a release" are different things, so say which.

| Label | Use it for |
| --- | --- |
| `bug` | A wrong answer, or a step that fails. Repeated by a maintainer, or say that it isn't yet |
| `documentation` | The page misled someone, even if the program works |
| `enhancement` | Something Exograph doesn't do |
| `question` | We need an answer from the reporter, or they need one from us |
| `accessibility` | A barrier for people with disabilities |
| `duplicate` | Closed in favour of another issue |
| `wontfix` | Closed, with the reason |
| `good first issue` | Scoped with the [starter template](../../contributing/starters.md#maintainer-checklist-and-starter-issue-template), and a maintainer will review it |

## Did they come back?

A first impression doesn't tell us whether Exograph is useful. About seven days after a
report, ask once, in the same issue. Don't ask someone who said no, and don't look for
people elsewhere.

> Thanks again for the report. One follow-up, if you like. Please leave out names and note
> text.
>
> 1. On how many days have you used Exograph since you wrote this? Zero is a useful answer.
> 2. The last time you looked something up, what kind of thing was it?
> 3. Was the answer right, and could you tell who it came from?
> 4. When you didn't use Exograph, what did you use instead?
> 5. What would have to change for you to use it next week?

Record only totals: how many you asked, how many answered, and how many used it on two or
more days. No answer means unknown. It doesn't mean they stopped. Stars, downloads and
thanks don't count as use. Keep names, handles and quotes out of the totals.

Once a week, write down the three problems that stopped the most people, and what you will
do about the first.

## Replies to start from

Change them to fit. Read them once as the person who will receive them.

**Something private was posted**

> Your post included something private, so I've taken it down. If it was a token or a key,
> please revoke it now. Copies may remain in email notifications. You're welcome to post
> again with [invented notes](https://github.com/bigthonk/exograph/blob/main/docs/launch/community/before-you-post.md).

**It belongs in a private report**

> Thank you. We handle reports like this privately, so I've moved the details to a private
> advisory and invited you to it. Please don't add more here. We'll continue there.

**We can repeat it**

> Thanks, I can repeat this with invented notes on [version or commit]. The steps are
> below. Next we'll [next step]. I can't give you a date.

**We can't repeat it yet**

> Thanks. I tried [steps] on [version or commit] and got [result]. What is the first step
> where yours differs?

**We won't do this**

> Thanks for explaining what you need. We won't add this, because [reason]. What you can do
> today is [alternative, or "nothing I know of"].
