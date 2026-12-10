# catalog

The catalog holds every product the shop sells, with its price and how many are in
stock. Prices are whole cents. `reserve_stock` takes items out of stock while a
customer pays and `release_stock` puts them back when payment fails.
