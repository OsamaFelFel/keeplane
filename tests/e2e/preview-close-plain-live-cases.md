# Closing the preview's plain port: live cases

Against the protected Docker preview, with a runner model and a model on
developers' own keys added for the run. Run it last: the port stays closed.
The requests of CLOSE-LIVE-01, 02 and 05 are every runtime path, with seven
methods, without a credential and with the callback key.

| ID | Action | Expected |
| --- | --- | --- |
| CLOSE-LIVE-01 | Ask the runtime paths on port 3000 before closing. | Some are answered; the admin view says open. |
| CLOSE-LIVE-02 | Run `up.py --close-plain-port` and ask again. | Every request is not found; the admin view says closed and fine. |
| CLOSE-LIVE-03 | A developer asks each model through port 5000. | Every call to the app goes to port 3443; both answer. |
| CLOSE-LIVE-04 | Offer the callback key of before the closing. | Refused; the new key is not. |
| CLOSE-LIVE-05 | Run `up.py` with no option. | Still closed, the key replaced again, both models answer. |
| CLOSE-LIVE-06 | A developer signs the command line in by device code and out; an admin signs out. | All work with the port closed. |
