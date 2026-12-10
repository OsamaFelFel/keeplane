# checkout

1. The customer presses Pay; `orders` calls `start_checkout`.
2. `orders` asks `catalog` to `reserve_stock` for each item.
3. The payment provider calls back; `confirm_payment` marks the order paid.
4. If payment fails, `release_stock` returns the items to stock.
