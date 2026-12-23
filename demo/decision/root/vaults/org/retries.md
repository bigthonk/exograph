---
title: Webhook retries
type: note
derived: true
author: mara
created: 2026-12-23
---
# Webhook retries

## Observations

- [alternative] Doubling the wait after each failure was turned down. The fifth attempt would come seven and a half minutes after the first, instead of two with code://example.test/juniper/webhooks/retry.py#L6-L7@d4766c6a894fea84c36f78a5288e369542cdf78d #stated (by:mara@6515eb8f 2026-12-23) src:[[Gateway limits]] (2026-03-02)
- [decision] Retry a failed webhook every 30 seconds, because the gateway blocks a sender that calls more than twice a minute. We looked at another way first, [[Webhook retries#^0ef09cdf7a1c]] code://example.test/juniper/webhooks/retry.py#retry_delay@d4766c6a894fea84c36f78a5288e369542cdf78d #stated (by:mara@6515eb8f 2026-12-23) src:[[Gateway limits]] (2026-03-02)
