---
title: Delivery checklist
type: note
derived: true
author: mara
created: 2026-12-23
---
# Delivery checklist

## Observations

- [decision] Include the module description code://example.test/juniper/webhooks/retry.py#L1@d4766c6a894fea84c36f78a5288e369542cdf78d and the wait calculation code://example.test/juniper/webhooks/retry.py#L6-L7@d4766c6a894fea84c36f78a5288e369542cdf78d in the runbook. #stated (by:mara@6515eb8f 2026-12-23) (2026-03-02)
- [decision] Keep the queue's backoff code://example.test/juniper/queue/worker.py#backoff@5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e separate from the experimental wait code://example.test/juniper/webhooks/retry.py#retry_delay@0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b until we can compare them. #stated (by:mara@6515eb8f 2026-12-23) (2026-03-02)
