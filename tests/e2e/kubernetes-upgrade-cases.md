# Helm upgrade and rollback on Kubernetes

These cases run on the protected developer release in kind (release `keeplane`,
namespace `keeplane-protected`), in `test_kind_upgrade_rollback.py`. They run on
every pull request and again in the release workflow, which first installs the
previous published release (when there is one) and upgrades it to the chart
about to be published, with the app image it pushed. Rollback restores the
Kubernetes objects of the earlier revision; it does not reverse database
changes, so a release that changes the database needs a restore from backup
([backup and restore](../../docs/guide/backup-and-restore.md)).

| Case | Given | Expected result |
| --- | --- | --- |
| UPG-01 Upgrade with a changed value | The release at its first revision; `helm upgrade` with the same values and `app.resources.requests.cpu=50m` (and, in a release run, the new chart and image) | The next revision is `deployed`, the app Deployment carries the changed request and the expected image, every Deployment and StatefulSet finishes rolling out and the public address answers `/health/ready`. |
| UPG-02 The pods run the expected image | The upgraded release | Every app pod runs one image digest; in a release run, exactly the digest that was pushed. |
| UPG-03 Rollback | `helm rollback` to the first revision | The release gets a new revision described as a rollback to the first, `deployed`; the app Deployment has the first revision's image and request again, and the public address answers `/health/ready`. |
