# Release notes and versions

## Version policy

Keeplane uses semantic versions, `X.Y.Z`. The command-line tool (the
`keeplane-cli` wheel), the app image and the Helm chart share one version and
are published together from one commit.

- **Before 1.0**, a minor version (`0.1` to `0.2`) may change settings, chart
  values, HTTP paths or the database. Each release says so below. A patch
  version (`0.1.0` to `0.1.1`) fixes problems and keeps settings and values.
- **From 1.0**, a minor version adds without breaking and only a major version
  may break.
- A release is a Git tag `vX.Y.Z` and a GitHub release with the wheel, the
  packaged chart, the stamped [component manifest](../architecture/component-manifest.md)
  and the licence notices. The image is
  `ghcr.io/osamafelfel/keeplane-server` and the chart
  `oci://ghcr.io/osamafelfel/charts/keeplane`, both at that version, with the
  image referenced by digest in the chart's default values.
- A release is made only by the release workflow, started by hand on `main`.
  It refuses a version that the wheel, the chart and the manifest do not all
  state, or a tag that exists. A published version is never replaced.
- **Owner step after the first release (once).** GitHub creates the two
  packages private. In GitHub Packages, set `keeplane-server` and
  `charts/keeplane` to public, then check as an anonymous user (no login):
  `helm pull oci://ghcr.io/osamafelfel/charts/keeplane --version X.Y.Z` and
  `crane digest ghcr.io/osamafelfel/keeplane-server:X.Y.Z`. Both must succeed;
  an install following the guide needs them public.
- If a release run stops after it pushed the image or the chart but before the
  GitHub release exists, nothing is half-trusted: the run's second job pushes
  only what the first job tested, and it asks the registry first. Open the
  failed run and choose **Re-run failed jobs**. The job skips an image or chart
  version whose content is exactly the tested one and pushes the rest. A
  registry answer that is neither "found" nor "not found" (for example a
  network or permission error) stops the job; run it again. A first publish can
  stop with `DENIED` on a package that does not exist yet; the job treats that
  as absent only when a follow-up tag list of the package says it is unknown.
  If it still stops with DENIED, the token cannot write the package (for
  example the package is linked to another repository): in GitHub Packages,
  open the package settings, give this repository write access, and re-run. If a version
  exists in the registry with different content (for example after starting a
  new run instead of re-running the old one), the job refuses and the
  repository owner must delete that package version in GitHub Packages before
  the workflow is run again with the same version.
- An upgrade is tested from the previous published release to the new one, and
  back with `helm rollback`, before a release is published. See
  [upgrade and roll back](kubernetes-installation-reference.md#upgrade-and-roll-back).

## 0.1.1

A patch release on the 0.1 line. Settings and chart values are unchanged.

- **Release install on kind:** the published release now installs and comes up
  on a kind cluster, fixing the install check that runs before a release.
- **Release-path check on pull requests:** a pull request check now runs the
  release install path, so a change that would break a release is found before
  it is merged.
- **Upgrade:** this is the first version that can be upgraded from a published
  release (`0.1.0`) and rolled back with `helm rollback`.

## 0.1.0

The first release.

- **Command-line tool:** `keeplane_cli-0.1.0-py3-none-any.whl`; install as in
  [install the CLI](cli-install.md).
- **Server:** the app image and chart above, for a Kubernetes install with
  PostgreSQL accounts, CLI sign-in and the managed gateway. Install with the
  [installation reference](kubernetes-installation-reference.md#install-a-published-release).
- **Images in a private registry:** every image has one value and one pull
  secret reaches every pod; the reference shows how to copy them by digest.
- **Not supported yet:** no earlier release exists to upgrade from, and no
  customer-run gateway version is supported; see the component manifest.
