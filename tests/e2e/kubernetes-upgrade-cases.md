# Helm upgrade and going back on Kubernetes

These cases run on the protected developer release in kind (release `keeplane`,
namespace `keeplane-protected`), in `test_kind_upgrade_rollback.py`. They run on
every pull request and again in the release workflow, which first installs the
previous published release (when there is one) and upgrades it to the chart
about to be published, with the app image it pushed. Every pull request also
runs them from release 0.1.2. A developer's protected calls, on a shared and on
their own key, run all the way through.

Rollback restores the Kubernetes objects of the earlier revision; it does not
reverse database changes. Where the upgrade changes the gateway's image, going
back therefore also restores the gateway's database from a dump taken just
before the upgrade, as in [Going back to
0.1.2](../../docs/guide/kubernetes-installation-reference.md#going-back-to-012).
The test leaves out two things that section asks for: the dump is not encrypted
(it stays in the database's pod and is removed there), and the newer store is
not dumped before it is emptied. The app's database is not restored
([backup and restore](../../docs/guide/backup-and-restore.md)).

| Case | Given | Expected result |
| --- | --- | --- |
| UPG-01 Upgrade with a changed value | The release at its first revision; `helm upgrade` with the same values and `app.resources.requests.cpu=50m` (and, in a release run, the new chart and image) | The next revision is `deployed`, the app Deployment carries the changed request and the expected image, every Deployment and StatefulSet finishes rolling out and the public address answers `/health/ready` and the developer's protected calls are answered. |
| UPG-02 The pods run the expected image | The upgraded release | Every app pod runs one image digest; in a release run, exactly the digest that was pushed. |
| UPG-03 Going back | `helm rollback` to the first revision. Where the upgrade changed the gateway's image: without `--wait`, then the gateway copies stopped, its database emptied and the dump restored, and the copies started | The release gets a new revision described as a rollback to the first, `deployed`; the app Deployment has the first revision's image and request again, the public address answers `/health/ready` and the developer's protected calls are answered. |

Where the upgrade changed the gateway's image, UPG-01 also sends the marked
requests of KDEV-05 ([developer cases](kubernetes-developer-cases.md)) to the
upgraded release, before going back. Each run makes new marks. It expects no
mark in any pod's log or in the gateway's database, and no row in the gateway's
request table that began after the marked requests started, by the database's
own clock.

Where the upgrade changed the gateway's image, UPG-03, and UPG-09 below, end
with one more upgrade, to the newer release again. After it they expect the
developer's calls answered; both gateway copies carrying the admin rule and the
four pins; a model, deleted and added again while calls run, answered by both
copies; and the same marked requests and search as above.

## Going back from a new install

This case runs in `test_kind_back_from_new_install.py`, in the release install
path job on every pull request, on a release installed fresh from this chart. It
follows [If the install started on this
version](../../docs/guide/kubernetes-installation-reference.md#if-the-install-started-on-this-version),
to release 0.1.2. It leaves out the dump, which nothing here restores.

| Case | Given | Expected result |
| --- | --- | --- |
| UPG-09 Back to an older gateway without its dump | Two models, a developer's protected calls answered; `helm upgrade` to the released chart and app image, the gateway copies stopped, its database emptied, the copies started and both models added again | The release gets a new revision, `deployed`; the app and the gateway run the released images; both models are added and approved; the developer's calls, with the same sign-in and saved key, are answered. |

## The upgrade check

These cases run on the same release, in `test_kind_upgrade_store_check.py`, in
the release install path job on every pull request. UPG-08 runs first, while
nothing is stored. The others use one model on the
shared key, answered by the fixture provider, and one signed-in developer.
UPG-06 installs the chart and image built from a commit from before the
gateway's admin limit (47d40ba). The recovery commands are read from
[the gateway's admin limit, and recovery](../../docs/guide/gateway-recovery.md)
and run as written, with `psql` and its password file in the fixture database's
pod. UPG-11 runs the managed gateway's steps of [rotate the gateway
keys](../../docs/guide/gateway-configuration.md#rotate-the-gateway-keys), the
last step of that recovery, as written; the values its step 3 adds are written
by the test.

| Case | Given | Expected result |
| --- | --- | --- |
| UPG-08 A listed address stops the upgrade | No model stored; `helm upgrade` with a runner address on port 3443 in `app.runnerUrls` | The upgrade fails at the `pre-upgrade` check, whose failed Job names the setting and not the address; no app or gateway pod is recreated or restarted. |
| UPG-04 A stored row stops the upgrade | A model row the limit would not accept, written in the gateway's database and listed by both copies; `helm upgrade` with another listed runner address | The upgrade fails at the `pre-upgrade` check, whose failed Job names that row only and counts one; no app or gateway pod is recreated or restarted, and both copies and the public address still answer the model. |
| UPG-05 The guide's steps, then the upgrade | The guide's commands: the database read from the release's values and its Secret, a connection made, every gateway copy stopped, the rows listed, the one row deleted and the copies started; then the same upgrade | The model answers again after the steps; the upgrade is `deployed`, every app and gateway pod is new, each copy answers and carries this install's admin rule and four pinned settings. |
| UPG-10 A gateway cut off by a stored row | The stored setting of GAL-LIVE-06 in the gateway's database, and both gateway pods deleted, so that no copy is ready | No copy answers, on the admin port or for a model call; `helm upgrade` fails at the `pre-upgrade` check, whose failed Job names "A gateway that is cut off". After the guide's PostgreSQL commands, which list the row and delete one, both enrollers enrol, the public address and each copy answer with this install's admin rule and pins, and the check passes. |
| UPG-11 The gateway keys replaced by the guide's steps | Calls running; the guide's commands for a managed gateway, with both `helm upgrade` runs made with `--wait` | Before the switch, the shared address and each copy accept both next keys, and before the old keys are removed each app pod holds the new files. Afterwards each copy refuses the old admin key and accepts the new one, `check_credentials` passes with the same models and approvals and no next keys, and a model added then is enrolled and answered by both copies. The unanswered calls are reported, with no limit set on them. |
| UPG-06 Upgrade from the release without the limit | That release installed with the enroller and two copies, no copy carrying an admin rule, a model enrolled and answered; `helm upgrade` to this chart and image | The check passes, every app and gateway pod is new (four before and four after), the app pods run the old image's digest before and the new one's after, the enrollers enrol again, each copy answers and carries the rule and pins. The time calls go unanswered is measured and reported, with no limit set on it. |
| UPG-07 An upgrade repairs a gateway that is not answering | A model that answers; the release then upgraded to a wrong gateway database address and the copy still serving deleted, so that no copy answers (`test_kind_upgrade_repair.py`) | An upgrade with the address corrected fails at the check, whose failed Job names both ways forward. Run as written, the guide's commands for a gateway that is not answering then succeed: the upgrade with `gateway.storeCheck.enabled=false` runs no check, says it is off, and every copy answers with this install's admin rule and pins; the check run by hand in an app pod passes; the upgrade with the check on runs it and succeeds. |
