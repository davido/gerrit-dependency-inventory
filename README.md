# Gerrit dependency inventory

[**Browse the report →**](https://davido.github.io/gerrit-dependency-inventory/)

Maven artifacts and dependency edges collected from Gerrit's Bazel release
closure. The WAR manifest separates shipped artifacts from build-only inputs.
Source-built JARs and JGit core dependencies are listed separately.

## Refresh

Requires Python 3.10+, Bazelisk, and a Gerrit checkout with
`//Documentation:release_sbom` and its graph-facts output.

```bash
python3 generate.py --workspace ../gerrit5
python3 publish.py
```

`generate.py` builds the SBOM, queries JGit core, updates `data/`, and renders
`site/index.html`. It keeps the previous changed snapshot for added/removed
artifacts, version updates, scope changes, and dependency edges. Identical
input produces identical output. `config.json` holds the default checkout and
Bazel targets. Tracked Gerrit edits require `--allow-dirty` and are recorded.

`publish.py` validates the data, runs tests, commits repository files, and
pushes `main`. GitHub Actions checks the snapshot and deploys Pages. It does
not rebuild Gerrit in CI.

```bash
python3 generate.py --render-only   # render committed data without Bazel
python3 -m http.server 8000 --directory site
python3 publish.py --dry-run        # validate without publishing
python3 publish.py --init           # first publication: create repo + enable Pages
```

Open <http://localhost:8000> for the local report.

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
