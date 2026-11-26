#!/usr/bin/env python3
"""Refresh the Bazel inventory, exports and static report."""
import argparse
import collections
import csv
from datetime import datetime, timezone
import hashlib
import html
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
INPUTS = ['release-sbom.cyclonedx.json', 'release-maven-graph.json',
          'release-war-labels.tsv', 'maven-lock.json', 'jgit-core-maven.txt']


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def json_text(value):
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + '\n'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def coordinate(value):
    parts = value.split(':')
    require(len(parts) in (3, 4, 5) and all(parts), f'Invalid coordinate: {value}')
    # rules_jvm_external tags use G:A:V[:classifier[:extension]].
    return {'group': parts[0], 'artifact': parts[1], 'version': parts[2],
            'classifier': parts[3] if len(parts) > 3 else '',
            'extension': parts[4] if len(parts) > 4 else 'jar'}


def model(directory, source):
    facts = read_json(directory / 'release-maven-graph.json')
    sbom = read_json(directory / 'release-sbom.cyclonedx.json')
    lock = read_json(directory / 'maven-lock.json')
    labels = [line.split('\t', 1) for line in
              (directory / 'release-war-labels.tsv').read_text().splitlines() if line]
    require(all(len(row) == 2 for row in labels), 'Invalid packaged-JAR manifest')
    owners = {owner for _, owner in labels}
    require(facts and isinstance(facts, list), 'Empty graph facts')
    require(len({row['coord'] for row in facts}) == len(facts), 'Duplicate coordinates')
    names = {row['coord'] for row in facts}
    jgit = sorted(set((directory / 'jgit-core-maven.txt').read_text().splitlines()))
    nodes = []
    for row in sorted(facts, key=lambda row: row['coord']):
        require(re.fullmatch('[0-9a-f]{64}', row['sha256']) is not None,
                'Missing SHA-256: ' + row['coord'])
        require(row.get('label'), 'Missing producer label: ' + row['coord'])
        require(set(row['deps']) <= names, 'Unresolved edge: ' + row['coord'])
        nodes.append(dict(coordinate(row['coord']), coordinate=row['coord'],
                          scope='shipped' if row['label'] in owners else 'build-only',
                          sha256=row['sha256'], label=row['label'],
                          dependencies=sorted(set(row['deps'])), jgit_core=row['coord'] in jgit))
    reverse = collections.defaultdict(list)
    for node in nodes:
        for dep in node['dependencies']:
            reverse[dep].append(node['coordinate'])
    for node in nodes:
        node['dependents'] = sorted(reverse[node['coordinate']])
    built = []
    for component in sbom['components']:
        props = {p['name']: p['value'] for p in component.get('properties', [])}
        if props.get('gerrit:sbom:origin') != 'third-party-maven':
            built.append({'name': component['name'], 'version': component.get('version', ''),
                          'label': props.get('gerrit:sbom:ownerLabel', ''),
                          'origin': props.get('gerrit:sbom:origin', 'unknown'),
                          'scope': props.get('gerrit:sbom:inclusion', 'unknown'),
                          'ref': component['bom-ref']})
    built.sort(key=lambda n: n['ref'])
    refs = collections.Counter(c['bom-ref'] for c in sbom['components'])
    duplicates = sorted(ref for ref, count in refs.items() if count > 1)
    dangling = sorted({ref for edge in sbom['dependencies']
                       for ref in [edge['ref'], *edge['dependsOn']]} - refs.keys())
    warnings = []
    if duplicates:
        warnings.append({'code': 'duplicate_sbom_identity', 'message':
            'The input SBOM merges artifact identities. This inventory preserves raw Maven coordinates.',
            'details': duplicates})
    if dangling:
        warnings.append({'code': 'dangling_sbom_edges', 'message':
            'The input SBOM contains unresolved dependency references.', 'details': dangling})
    hashes = {name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in INPUTS}
    result = {'schema_version': 1, 'source': source, 'input_hashes': hashes,
              'nodes': nodes, 'source_built': built, 'jgit_core': jgit,
              'resolved': [{'key': key, 'version': value['version']}
                           for key, value in sorted(lock['artifacts'].items())],
              'warnings': warnings,
              'summary': {'maven': len(nodes), 'shipped': sum(n['scope'] == 'shipped' for n in nodes),
                          'build_only': sum(n['scope'] == 'build-only' for n in nodes),
                          'source_built': len(built), 'edges': sum(len(n['dependencies']) for n in nodes),
                          'lockfile': len(lock['artifacts']), 'jgit_core': len(jgit)}}
    result['fingerprint'] = hashlib.sha256(json_text(result).encode()).hexdigest()
    return result


def changes(current, previous):
    if not previous:
        return {'baseline': True, 'added': [], 'removed': [], 'versions': [], 'scopes': [],
                'edges_added': [], 'edges_removed': []}
    old = {n['coordinate']: n for n in previous['nodes']}
    new = {n['coordinate']: n for n in current['nodes']}
    added, removed = set(new) - set(old), set(old) - set(new)
    def identity(node):
        return (node['group'], node['artifact'], node['classifier'], node['extension'])
    old_ids, new_ids = collections.defaultdict(list), collections.defaultdict(list)
    for key in removed:
        old_ids[identity(old[key])].append(key)
    for key in added:
        new_ids[identity(new[key])].append(key)
    versions = []
    for key in sorted(old_ids.keys() & new_ids.keys()):
        if len(old_ids[key]) == len(new_ids[key]) == 1:
            before, after = old_ids[key][0], new_ids[key][0]
            versions.append({'before': before, 'after': after})
            added.remove(after)
            removed.remove(before)
    scopes = [{'coordinate': key, 'before': old[key]['scope'], 'after': new[key]['scope']}
              for key in sorted(set(old) & set(new)) if old[key]['scope'] != new[key]['scope']]
    def edges(nodes):
        return {(key, dep) for key, node in nodes.items() for dep in node['dependencies']}
    old_edges, new_edges = edges(old), edges(new)
    return {'baseline': False, 'previous_commit': previous['source']['commit'],
            'added': sorted(added), 'removed': sorted(removed), 'versions': versions, 'scopes': scopes,
            'edges_added': sorted(new_edges - old_edges), 'edges_removed': sorted(old_edges - new_edges)}


def tsv(header, rows):
    output = io.StringIO(newline='')
    writer = csv.writer(output, delimiter='\t', lineterminator='\n')
    writer.writerow(header)
    writer.writerows(rows)
    return output.getvalue()


def exports(snapshot, previous):
    nodes = snapshot['nodes']
    files = {'inventory.json': json_text(snapshot), 'summary.json': json_text(snapshot['summary']),
             'changes.json': json_text(changes(snapshot, previous))}
    for name, selected in [('maven-closure.txt', nodes),
                           ('maven-shipped.txt', [n for n in nodes if n['scope'] == 'shipped']),
                           ('maven-build-only.txt', [n for n in nodes if n['scope'] == 'build-only'])]:
        files[name] = ''.join(n['coordinate'] + '\n' for n in selected)
    files['maven-dependencies.tsv'] = tsv(['coordinate', 'inclusion', 'sha256', 'bazel_label'],
        [(n['coordinate'], n['scope'], n['sha256'], n['label']) for n in nodes])
    files['maven-edges.tsv'] = tsv(['dependency_from', 'dependency_to'],
        [(n['coordinate'], dep) for n in nodes for dep in n['dependencies']])
    files['source-built-jars.tsv'] = tsv(['name', 'version', 'origin', 'inclusion', 'bazel_label', 'sbom_ref'],
        [(n['name'], n['version'], n['origin'], n['scope'], n['label'], n['ref']) for n in snapshot['source_built']])
    files['all-resolved-maven.tsv'] = tsv(['lockfile_artifact_key', 'version'],
        [(n['key'], n['version']) for n in snapshot['resolved']])
    groups = collections.defaultdict(collections.Counter)
    for n in nodes:
        groups[n['group']][n['scope']] += 1
    files['maven-groups.tsv'] = tsv(['group', 'shipped_artifacts', 'build_only_artifacts'],
        [(group, counts['shipped'], counts['build-only']) for group, counts in sorted(groups.items())])
    return files


def write_exports(snapshot, previous, directory, check=False):
    for name, content in exports(snapshot, previous).items():
        path = directory / name
        if check:
            require(path.is_file() and path.read_text() == content, 'Stale export: ' + name)
        else:
            path.write_text(content, encoding='utf-8')


def render(snapshot, previous, output, config):
    output.mkdir(parents=True, exist_ok=True)
    payload = dict(snapshot, changes=changes(snapshot, previous))
    safe_json = json.dumps(payload, ensure_ascii=True, sort_keys=True).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    template = (ROOT / 'web/index.html').read_text()
    page = template.replace('@@DATA@@', safe_json).replace('@@REPOSITORY@@', html.escape(config['repository'], quote=True))
    (output / 'index.html').write_text(page, encoding='utf-8')
    for name in ('app.js', 'style.css'):
        shutil.copyfile(ROOT / 'web' / name, output / name)
    destination = output / 'data'
    destination.mkdir(exist_ok=True)
    for path in DATA.iterdir():
        if path.suffix in ('.json', '.tsv', '.txt'):
            shutil.copyfile(path, destination / path.name)
    (output / '.nojekyll').write_text('')


def command(args, cwd, capture=False):
    return subprocess.run(args, cwd=cwd, check=True, text=True,
                          stdout=subprocess.PIPE if capture else None).stdout


def refresh(workspace, config, allow_dirty=False):
    require((workspace / '.git').exists(), 'Not a Gerrit checkout: ' + str(workspace))
    bazel = shutil.which('bazelisk') or shutil.which('bazel')
    require(bazel, 'Install bazelisk or bazel')
    dirty = bool(command(['git', 'diff', 'HEAD', '--'], workspace, capture=True))
    require(not dirty or allow_dirty, 'Tracked Gerrit edits found; commit them or use --allow-dirty')
    source = {'commit': command(['git', 'rev-parse', 'HEAD'], workspace, True).strip(),
              'dirty': dirty, 'target': '//:release', 'sbom_target': config['sbom_target'],
              'jgit_target': config['jgit_target'],
              'bazel_version': (workspace / '.bazelversion').read_text().strip()}
    if dirty:
        diff = command(['git', 'diff', 'HEAD', '--binary', '--'], workspace, True)
        source['patch_sha256'] = hashlib.sha256(diff.encode()).hexdigest()
    command([bazel, 'build', '--noannounce_rc', config['sbom_target']], workspace)
    require(config['sbom_target'].startswith('//') and ':' in config['sbom_target'], 'Expected a root-workspace SBOM target')
    package, target = config['sbom_target'][2:].split(':', 1)
    base = workspace / 'bazel-bin' / package / target
    require(base.with_suffix('.graph.json').is_file(), 'SBOM target did not emit graph facts')
    source['configuration'] = base.resolve().parents[len(Path(package).parts) + 1].name
    query = command([bazel, 'query', '--noannounce_rc',
        f'attr(tags, "maven_coordinates=", deps({config["jgit_target"]}))', '--output=build'], workspace, True)
    jgit = sorted(set(re.findall(r'"maven_coordinates=([^"\n]*)"', query)))
    require(jgit, 'JGit query returned no Maven coordinates')
    with tempfile.TemporaryDirectory() as tmp:
        staged = Path(tmp)
        for src, dest in [(base.with_suffix('.cyclonedx.json'), INPUTS[0]),
                          (base.with_suffix('.graph.json'), INPUTS[1]),
                          (workspace / 'bazel-bin/release.war.labels.txt', INPUTS[2]),
                          (workspace / 'external_deps.lock.json', INPUTS[3])]:
            shutil.copyfile(src, staged / dest)
        (staged / INPUTS[4]).write_text(''.join(c + '\n' for c in jgit))
        snapshot = model(staged, source)
        current_path = DATA / 'inventory.json'
        current = read_json(current_path) if current_path.exists() else None
        previous_path = DATA / 'previous.json'
        previous = read_json(previous_path) if previous_path.exists() else None
        if current and current['fingerprint'] != snapshot['fingerprint']:
            previous = current
            previous_path.write_text(json_text(previous))
        snapshot['collected_at'] = (current['collected_at'] if current and current['fingerprint'] == snapshot['fingerprint']
                                    else datetime.now(timezone.utc).isoformat(timespec='seconds'))
        for name in INPUTS:
            shutil.copyfile(staged / name, DATA / name)
        write_exports(snapshot, previous, DATA)
        return snapshot, previous


def load_checked():
    snapshot = read_json(DATA / 'inventory.json')
    reconstructed = model(DATA, snapshot['source'])
    reconstructed['collected_at'] = snapshot['collected_at']
    require(reconstructed == snapshot, 'Input snapshot and inventory.json disagree; regenerate from Gerrit')
    previous_path = DATA / 'previous.json'
    previous = read_json(previous_path) if previous_path.exists() else None
    write_exports(snapshot, previous, DATA, check=True)
    return snapshot, previous


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, help='Gerrit checkout; default from config.json')
    parser.add_argument('--render-only', action='store_true', help='Validate committed data and rebuild HTML without Bazel')
    parser.add_argument('--allow-dirty', action='store_true', help='Record tracked source edits in provenance')
    parser.add_argument('--output', type=Path, default=ROOT / 'site')
    args = parser.parse_args(argv)
    config = read_json(ROOT / 'config.json')
    snapshot, previous = (load_checked() if args.render_only else
        refresh((args.workspace or ROOT / config['workspace']).resolve(), config, args.allow_dirty))
    render(snapshot, previous, args.output.resolve(), config)
    print(json_text(snapshot['summary']).strip())
    print('Report:', args.output.resolve() / 'index.html')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print('generate:', error, file=sys.stderr)
        sys.exit(1)
