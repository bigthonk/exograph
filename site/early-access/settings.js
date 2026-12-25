// What the early-access form needs before it opens. README.md of site/early-access/ says what the
// owner decides and tests first. The whole file is public: no keys, tokens or secret addresses.
export const settings = {
  // Where a request goes. While this is null, the form is closed and the page connects to
  // nothing. To open it, also name the address's origin in the connect-src of index.html.
  endpoint: null,
  // These three are also written in index.html, in the paragraph with the id "kept". Do not change
  // them after the first request, also when the form closes, until the last one has been deleted.
  // The person or organisation that receives the requests, as visitors should read it.
  operator: null,
  // The email address a visitor writes to, to have a request deleted.
  deletionContact: null,
  // How many days a request is kept, 365 at most.
  keepDays: null,
  // The day the retry and deletion test of README.md last passed with this endpoint, as 2027-01-31.
  deletionTested: null,
  // An amount to ask about: the currency, the number and what it is for. Null asks without one.
  priceToAskAbout: null,
};
