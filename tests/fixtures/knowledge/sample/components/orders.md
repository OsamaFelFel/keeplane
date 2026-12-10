# orders

Orders turns a cart into a paid order. The cart lives in memory per customer;
`start_checkout` asks the catalog to reserve stock, then waits for `confirm_payment`.
An order moves through OrderStatus: open, paid, packed, shipped.
