// Only these public samples can be selected. Keep the extracts in sync
// with the synthetic fixtures using registry.test.mjs.
const scenarios = new Map([
  ['launch-reversal', {
    name: 'Launch reversal',
    question: 'Which launch date should Relay use?',
    steps: [
      {
        by: 'Alice · Original decision',
        evidence: 'The launch is Thursday.',
        detail: 'Alice shared the date with Scout. Relay will join later, without the chat.',
        next: 'Read Scout’s guess',
      },
      {
        by: 'Scout · AI inference',
        evidence: 'The launch may depend on the accessibility review.',
        detail: 'The checklist says the review is pending. It doesn’t say whether the launch depends on it.',
        next: 'See what Relay finds',
      },
      {
        by: 'Alice · Correction',
        evidence: 'The launch is Friday.',
        detail: 'Relay can trace Friday back to Alice. Thursday is history. The reason is still unconfirmed.',
      },
    ],
  }],
  ['disputed-inference', {
    name: 'Disputed AI inference',
    question: 'Did anyone approve a February launch?',
    steps: [
      {
        by: 'triage-bot · AI inference',
        evidence: 'Heron launches on 2027-02-03, to match the release calendar',
        detail: 'An agent moved Heron’s launch four months earlier. The payments team’s plan depends on it.',
        next: 'Check the citation',
      },
      {
        by: 'Release calendar 2026-11',
        evidence: 'Heron | 2027-06-02',
        detail: 'The calendar the bot cited still says June. The new date came from an inference.',
        next: 'Read the launch review',
      },
      {
        by: 'Dario · Launch review',
        evidence: '…the launch review did not agree to that date, and the release calendar still says 2027-06-02',
        detail: 'The bot’s entry still stands in the project note. Payments put its plan on hold until the team confirms a date.',
      },
    ],
  }],
  ['stale-decision', {
    name: 'Stale architecture decision',
    question: 'Do we still retry every 30 seconds?',
    steps: [
      {
        by: 'Mara · Original decision',
        evidence: 'Retry a failed webhook every 30 seconds, because the gateway blocks a sender that calls more than twice a minute.',
        detail: 'Mara pinned her decision to retry_delay, which returned 30. She ruled out doubling the delay.',
        next: 'Inspect the code',
      },
      {
        by: 'Theo · Pinned function changed',
        evidence: 'return 30 * 2 ** (attempt - 1)',
        detail: 'The wait now doubles after each failure. Code drift prompts a review. Only an explicit correction replaces Mara’s decision.',
        next: 'Find the correction',
      },
      {
        by: 'Theo · Correction',
        evidence: 'Double the wait after each failed webhook. The gateway was down for five minutes, and attempts 30 seconds apart gave up after two.',
        detail: 'Theo replaced the decision on 9 June 2026. Mara’s original reasoning is still there for the next engineer.',
      },
    ],
  }],
]);
