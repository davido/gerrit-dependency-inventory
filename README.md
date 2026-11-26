# Gerrit dependency inventory

[**Browse the report →**](https://davido.github.io/gerrit-dependency-inventory/)

Maven artifacts and dependency edges collected from Gerrit's Bazel release
closure. The WAR manifest separates shipped artifacts from build-only inputs.
Source-built JARs and JGit core dependencies are listed separately.

## Refresh

Requires Python 3.10+, Bazelisk, and a Gerrit checkout with
`//Documentation:release_sbom` and its graph-facts output. Check out the
Gerrit revision you want to inventory before running these commands.

1. Generate a new snapshot:

```bash
cd ~/projects/gerrit-dependency-inventory
git switch main
git pull --ff-only origin main
python3 generate.py --workspace ../gerrit5
git diff --stat
git diff -- data/summary.json data/changes.json
```

`generate.py` builds the SBOM, queries JGit core, updates `data/`, and renders
`site/index.html`. It keeps the previous changed snapshot for added/removed
artifacts, version updates, scope changes, and dependency edges. Identical
input produces identical output. `config.json` holds the default checkout and
Bazel targets. If the Gerrit checkout has tracked edits that should be
included, generate with:

```bash
python3 generate.py --workspace ../gerrit5 --allow-dirty
```

This records the dirty state and a hash of the source diff in the snapshot.
Use a clean checkout for a snapshot reproducible from its commit alone.

2. Validate and preview:

```bash
python3 publish.py --dry-run
python3 -m http.server 8000 --directory site
```

Open <http://localhost:8000>. Stop the preview with Ctrl+C when finished.

3. Commit and push the reviewed snapshot:

```bash
python3 publish.py --message "Refresh dependency inventory"
```

`publish.py` validates the data, runs tests, commits repository files, and
pushes `main`. GitHub Actions checks the snapshot and deploys Pages. It does
not rebuild Gerrit in CI. For a snapshot refresh, the files to commit are
the generated files under `data/`, including `previous.json` when created.
The publisher also stages changes to the README, configuration, scripts,
templates, tests, and workflow; review any such edits before publishing.
`site/` is ignored and rebuilt by the workflow. No separate HTML upload,
release tag, or push to the Gerrit source repository is needed.

4. Check the deployment (requires GitHub CLI):

```bash
gh run list --repo davido/gerrit-dependency-inventory --workflow pages.yml --limit 5
gh run watch <run-id> --repo davido/gerrit-dependency-inventory --exit-status
```

Replace `<run-id>` with the run for the commit just pushed. A successful
deployment updates the [published report](https://davido.github.io/gerrit-dependency-inventory/).

To rebuild the report from the existing snapshot without collecting new
dependencies:

```bash
python3 generate.py --render-only
```

## Data

- [All Maven coordinates](data/maven-closure.txt), [shipped](data/maven-shipped.txt), [build-only](data/maven-build-only.txt)
- [Artifacts, hashes and labels](data/maven-dependencies.tsv), [dependency edges](data/maven-edges.tsv)
- [Source-built JARs](data/source-built-jars.tsv), [JGit core](data/jgit-core-maven.txt)
- [Inventory JSON](data/inventory.json), [changes](data/changes.json), [input SBOM](data/release-sbom.cyclonedx.json)

Scope is one target and recorded configuration, not every Gerrit/JGit module
or test. npm, native/system libraries, and toolchains are outside this Java
inventory. Maven-to-Maven edges do not describe first-party API calls.
Artifact counts are not counts of libraries that need rewriting.

The input SBOM currently collapses classifier identities for JFFI. The report
flags this; inventory coordinates and edges retain the raw classifier values.
Do not treat the original SBOM as fully validated.

[SBOM source change](https://gerrit-review.googlesource.com/c/gerrit/+/645666).
Apache-2.0.
