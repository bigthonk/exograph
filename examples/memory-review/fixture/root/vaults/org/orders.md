---
title: Orders
type: project
derived: true
author: noor
created: 2026-09-01
---
# Orders

## Observations

- [decision] Hold an unpaid order for 24 hours code://example.test/copperplate/shop/orders.py#hold_hours@097a2112b055717843e1b4fec6d1eaafee91bca9 #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)
- [decision] Refund up to 50 without asking code://example.test/copperplate/shop/orders.py#refund_limit@097a2112b055717843e1b4fec6d1eaafee91bca9 #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)
- [decision] Keep a finished order five days code://example.test/copperplate/shop/orders.py#pickup_days@097a2112b055717843e1b4fec6d1eaafee91bca9 #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)
- [contradiction] The bank takes two days, so an unpaid order needs 48 hours [[Orders#^54ccbedd8eb4]] code://example.test/copperplate/shop/orders.py#hold_hours@097a2112b055717843e1b4fec6d1eaafee91bca9 #stated (by:kit 2026-10-05) src:[[Planning]] (2026-10-05)
- [supersedes] Keep a finished order seven days [[Orders#^0761cd9732e3]] code://example.test/copperplate/shop/orders.py#pickup_days@84ea6507fa044bf2327b4ef85014af2328619ba1 #stated (by:noor 2026-10-07) src:[[Planning]] (2026-10-07)
