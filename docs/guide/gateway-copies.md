# Gateway copies

On the gateway Keeplane installs and protects (the Docker preview, and
Kubernetes with `gateway.enroller.enabled=true`), **Models and routing** has a
**Gateway copies** section for admins. It shows what each gateway copy shows
now. A customer-run gateway has no such section.

Keeplane reads each copy when the page opens and when you choose **Check
again**. A copy is named by its Pod; the Docker preview has one, shown as "The
gateway". The same answer is at `GET /api/gateway-copies` for a signed-in admin.

## What each state means

| State | Meaning | What to do |
| --- | --- | --- |
| Up to date | The copy has loaded what the gateway's store and configuration file define, and its guard carries every model Keeplane set up. | Nothing. |
| A change not yet shown | A model was added, changed or removed, and the copy's guard does not carry that yet. The section names the model, the change and since when. | Nothing. This is normal for up to 5 minutes; check again then. |
| Behind | The copy has not loaded a change, reports a failed reload, cannot read the store (3 reads in a row failed), or still does not carry a change after 5 minutes. | Developers are refused on this copy. See [a change a copy has not shown](gateway-recovery.md#a-change-a-copy-has-not-shown). |
| Cannot be read | Keeplane got no answer from the copy. | Check that the copy is running and ready, and read its logs. |

Holders of the gateway runtime key on the gateway's private port can still be
answered by a copy that is behind until it heals.

## Ask

**Ask** in Keeplane uses a model only when every copy shows it as set up.
Otherwise it answers that the model is not ready on every gateway copy and sends
no request. That is normal for a few minutes after any model is added, changed
or removed. A model that only the gateway's configuration file defines needs
each copy to list it.

## Below the copies

- **Every copy has shown**: changes of the last day that are now shown
  everywhere, including one that was saved as "not yet confirmed".
- **Never enrolled**: a model set up in Keeplane that was added to the gateway
  outside Keeplane in a form Keeplane cannot protect. It is not waited for.
- **Temporary key check models**: a key replacement checks the new key with a
  model named `keeplane-keycheck-...` and removes it again. If that fails, the
  next replacement removes it. It has no setup, so it gets no work.
