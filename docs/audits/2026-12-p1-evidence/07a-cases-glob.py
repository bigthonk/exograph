N = 1_900_000
glob = "*/" * N + "x"
R = "example.test/acme/payments"
cases = [
 ("baseline-code-path", "search", {"query":"widget","scope":["code"],"path":"src/**/*.rs"}),
 ("glob-code", "search", {"query":"widget","scope":["code"],"path":glob}),
 ("glob-notes", "search", {"query":"widget","scope":["notes"],"path":glob}),
 ("glob-symbol-defs", "symbol", {"op":"definitions","name":"widget","path":glob}),
 ("glob-history-log", "history", {"op":"log","repo":[R],"path":glob}),
]
