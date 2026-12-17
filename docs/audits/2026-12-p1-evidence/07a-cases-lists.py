R = "example.test/acme/payments"
N = 150_000
cases = [
 ("lang-150k", "search", {"query":"widget","scope":["code"],"lang":["l%d" % i for i in range(N)]}),
 ("kind-150k-code", "search", {"query":"widget","scope":["code"],"kind":["k%d" % i for i in range(N)]}),
 ("kind-150k-notes", "search", {"query":"widget","scope":["notes"],"kind":["k%d" % i for i in range(N)]}),
 ("repo-150k", "search", {"query":"widget","scope":["code"],"repo":["*/*/p%d*" % i for i in range(N)]}),
 ("vault-150k", "search", {"query":"widget","scope":["notes"],"vault":["person/a%d*" % i for i in range(N)]}),
 ("symbol-kind-150k", "symbol", {"op":"definitions","name":"widget","kind":["k%d" % i for i in range(N)]}),
 ("symbol-repo-150k", "symbol", {"op":"definitions","name":"widget","repo":["*/*/p%d*" % i for i in range(N)]}),
 ("history-repo-150k", "history", {"op":"log","repo":["*/*/p%d*" % i for i in range(N)]}),
 ("status-repo-150k", "status", {"repo":["*/*/p%d*" % i for i in range(N)]}),
]
