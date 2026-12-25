# Early access: is managed hosting worth building?

The page in [`tests/page/`](tests/page/) says what visitors can use free today, says that managed
hosting is only an idea, and holds a form for people who would want it. The form asks for an email
address and, if the visitor likes, what they would use it for and whether they would pay.

**The page is not on the website.** Publishing leaves out folders named `tests`, and a test here
checks that. [Put it on the website](#put-it-on-the-website) says how it gets there.

**The form is closed.** [`settings.js`](tests/page/settings.js) names no endpoint, so every field
is disabled, the page says that the form isn't open, and its policy (`connect-src 'none'`) lets it
connect to nothing. It stays closed when a setting is missing or wrong, when a script does not
load and when JavaScript is off.

## Try it

```sh
node site/early-access/tests/preview.mjs --closed
node site/early-access/tests/preview.mjs
```

The first shows the page as it is. The second opens the form for an invented operator, with a mock
endpoint that keeps requests in memory until you stop it, and prints the email addresses that
cause a duplicate or a fault. Use invented data. Both listen on your machine only, at
<http://127.0.0.1:8758/early-access/>.

With the [browser test setup](../../ui/e2e/README.md) of `ui/`, run the tests from the repository
root:

```sh
node --test site/early-access/*.test.mjs
```

## Put it on the website

For [#767](https://github.com/bigthonk/exograph/issues/767), which owns the site's routes. A merge
to `main` publishes the page once these steps are done, closed or open.

1. `git mv site/early-access/tests/page/* site/early-access/`. The page's links already fit there.
2. In [`tests/mock.mjs`](tests/mock.mjs), replace each `./page/` with `../`, and in this file
   `tests/page/` with nothing. Remove the test in `gate.test.mjs` that keeps the page out of the
   export.
3. Remove the `robots` line of `index.html` when the site links to the page, and run
   `node scripts/discovery/discovery.mjs write`.

## Before it opens

The owner decides these things, and records them under [`docs/decisions/`](../../docs/decisions/):

- who receives the requests, who else can read them, and which provider stores them where;
- how many days they are kept, and what deletes them on time;
- who reads the deletion mailbox, and how soon they act;
- whether to ask about an amount. It is research, not a price: the page calls it that, and no
  amount is promised to anyone;
- that the page's words about purpose and consent are right for the places visitors live in.

Then run the **retry and deletion test** on the real endpoint, with invented data. Copy
`settings.js` to a file `settings.mjs` outside the repository and fill it in. Today stands in for
`deletionTested`.

```sh
node site/early-access/tests/check-endpoint.mjs /path/to/settings.mjs
```

This sends invented requests with the page's own words of consent, some twice and two at the same
time. It fails when the endpoint takes a retry for a new request, when an answer gives away that
an address is known, or when the page could not read or understand an answer. Look in the store as
it says.

For the rest, use a mailbox you control, and give the same file to the preview. During the test,
the endpoint has to accept the origin `http://127.0.0.1:8758` as well.

```sh
node site/early-access/tests/preview.mjs /path/to/settings.mjs
```

1. Send a request with an answer to every question. Find every copy: the store, notification
   mails, spreadsheets and exports, the logs of the endpoint and its proxy, and backups.
   No log may hold the address or an answer.
2. Send a second request with the same address and other answers. Both must be found under it.
3. Ask for deletion through the published contact, from that mailbox, as a visitor would.
4. Look in every place of step 1 again. Nothing may be left. For backups, write down the day
   they expire. It has to fall within the days the page promises.
5. Send a new request. Let it reach the end of its days, with the clock or the limit moved for
   the test, and check that every copy goes without anyone's help.
6. Delete what is left of the test, and stop accepting the preview's origin.

If a step fails, the form stays closed. Run the test again when the endpoint, the provider or the
place of storage changes.

## Open it, and close it

One pull request, which the owner approves, does all of these:

- fill in [`settings.js`](tests/page/settings.js), with the day the retry and deletion test passed;
- in `index.html`, replace `connect-src 'none'` with `connect-src` and the endpoint's origin,
  such as `connect-src https://interest.example.org`;
- in `index.html`, replace the paragraph `<p id="kept">` with the one that the failing test
  prints. It names the operator, the days and the deletion contact for people who sent their
  answers, also when the form is closed again or JavaScript is off.

The tests fail unless these fit. `settings.js` says what each setting is. **All of it is
public.** A form service's key, or a webhook address that lets anyone post, is a secret: keep it
in the endpoint and give the page an address that needs none. The page refuses an address with a
query, a fragment or a sign-in, and settings it does not know. It cannot recognise a secret in a
path.

To close the form, set `endpoint` to `null` and `connect-src` to `'none'`. Pages that visitors
have open can still send, so make the endpoint answer `unavailable` as well. Closing deletes
nothing. Leave `operator`, `deletionContact`, `keepDays` and the paragraph `kept` as they are
until the last request has been deleted, so that people still find out how long their answers are
kept and where to ask for deletion.

**After the first request, do not change `keepDays`, `operator` or `deletionContact`** until every
request has been deleted. The page can state only one set of terms, so people who agreed to the
earlier ones would read something else than what they agreed to.

## The endpoint

The page sends a `POST` with this JSON as its body, no cookies and no `Referer`, and does not
follow redirects. What the visitor left out is not in it.

| Field | What it is |
|---|---|
| `id` | A random UUID. A second try with the same answers, without a reload, has the same one |
| `email` | The visitor's address, at most 254 characters |
| `workflow` | Optional, at most 1,000 characters |
| `wouldPay` | Optional: `yes`, `maybe` or `no` |
| `askedAbout` | With `wouldPay`: the amount that the page named, or `null` |
| `agreedTo` | The terms and the consent, in the words the visitor saw |

It answers with JSON, `{"status": "<word>"}`. Only these pairs count:

| Word | HTTP status | When |
|---|---|---|
| `received` | 200 or 201 | The request is stored |
| `duplicate` | 200 or 409 | This `id` was stored before. It is not stored again |
| `invalid` | 400 or 422 | Refused, and not stored |
| `unavailable` | 429 or 503 | Too many requests, or closed. Not stored |

On anything else, and after 15 seconds, the page says that it can't tell whether the request
arrived, keeps the answers and says that sending them again now can't save them twice. That is
true only if the endpoint recognises the `id`. After a reload the same answers get a new `id`,
because the page stores nothing. They may then be kept twice, under one address.

The endpoint also has to

- answer the browser's `OPTIONS` request, and allow the origin `https://exograph.ai` and the
  header `Content-Type`;
- recognise an `id` also while the first request with it is still being stored;
- answer a new `id` in the same way, status and body, whether it knows the address or not, and
  keep both requests under the address. Any difference would tell whoever types an address
  whether that person is on the list;
- check the sizes and values itself and limit the rate, because anyone can call it;
- keep bodies, email addresses and IP addresses out of its logs and its error reports. The page
  does not say that anyone keeps them there.
