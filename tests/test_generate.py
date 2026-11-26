import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import generate
import publish


class InventoryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.source = {'commit': 'a' * 40, 'target': '//:release', 'dirty': False,
                       'configuration': 'darwin_x86_64-fastbuild', 'bazel_version': '9.3.0'}
        self.facts = [
            {'coord': 'org.example:a:1', 'label': '@maven//:a', 'sha256': 'a' * 64,
             'deps': ['org.example:b:2', 'org.example:b:2:native']},
            {'coord': 'org.example:b:2', 'label': '@maven//:b', 'sha256': 'b' * 64, 'deps': []},
            {'coord': 'org.example:b:2:native', 'label': '@maven//:b_native', 'sha256': 'c' * 64, 'deps': []},
        ]
        self.components = [{'name': 'a', 'bom-ref': 'pkg:maven/org.example/a@1',
                            'properties': [{'name': 'gerrit:sbom:origin', 'value': 'third-party-maven'}]},
                           {'name': 'b', 'bom-ref': 'pkg:maven/org.example/b@2',
                            'properties': [{'name': 'gerrit:sbom:origin', 'value': 'third-party-maven'}]},
                           {'name': 'b', 'bom-ref': 'pkg:maven/org.example/b@2',
                            'properties': [{'name': 'gerrit:sbom:origin', 'value': 'third-party-maven'}]},
                           {'name': 'gerrit', 'bom-ref': 'war:lib/gerrit.jar', 'properties': [
                               {'name': 'gerrit:sbom:origin', 'value': 'first-party'},
                               {'name': 'gerrit:sbom:inclusion', 'value': 'shipped'},
                               {'name': 'gerrit:sbom:ownerLabel', 'value': '//:gerrit'}]}]
        self.write_inputs()

    def write_inputs(self):
        (self.directory / generate.INPUTS[0]).write_text(json.dumps({'components': self.components, 'dependencies': []}))
        (self.directory / generate.INPUTS[1]).write_text(json.dumps(self.facts))
        (self.directory / generate.INPUTS[2]).write_text('WEB-INF/lib/a.jar\t@maven//:a\nWEB-INF/lib/b-native.jar\t@maven//:b_native\n')
        (self.directory / generate.INPUTS[3]).write_text(json.dumps({'artifacts': {'org.example:a': {'version': '1'}, 'org.example:b': {'version': '2'}}}))
        (self.directory / generate.INPUTS[4]).write_text('org.example:b:2\n')

    def test_classifiers_edges_and_scopes(self):
        snapshot = generate.model(self.directory, self.source)
        nodes = {n['coordinate']: n for n in snapshot['nodes']}
        self.assertEqual(3, snapshot['summary']['maven'])
        self.assertEqual(2, snapshot['summary']['shipped'])
        self.assertEqual(1, snapshot['summary']['build_only'])
        self.assertEqual(2, snapshot['summary']['edges'])
        self.assertEqual('native', nodes['org.example:b:2:native']['classifier'])
        self.assertNotEqual(nodes['org.example:b:2']['scope'], nodes['org.example:b:2:native']['scope'])
        self.assertEqual(['org.example:a:1'], nodes['org.example:b:2:native']['dependents'])
        self.assertEqual('duplicate_sbom_identity', snapshot['warnings'][0]['code'])

    def test_invalid_hash_fails(self):
        self.facts[0]['sha256'] = ''
        self.write_inputs()
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            generate.model(self.directory, self.source)

    def test_duplicate_coordinates_fail(self):
        self.facts.append(self.facts[0])
        self.write_inputs()
        with self.assertRaisesRegex(ValueError, 'Duplicate coordinates'):
            generate.model(self.directory, self.source)

    def test_dangling_raw_edge_fails(self):
        self.facts[0]['deps'].append('missing:artifact:1')
        self.write_inputs()
        with self.assertRaisesRegex(ValueError, 'Unresolved edge'):
            generate.model(self.directory, self.source)

    def test_deterministic_and_stale_export(self):
        first = generate.model(self.directory, self.source)
        second = generate.model(self.directory, self.source)
        self.assertEqual(first, second)
        generate.write_exports(first, None, self.directory)
        generate.write_exports(first, None, self.directory, check=True)
        (self.directory / 'maven-closure.txt').write_text('wrong\n')
        with self.assertRaisesRegex(ValueError, 'Stale export'):
            generate.write_exports(first, None, self.directory, check=True)

    def test_added_removed_versions_and_scopes(self):
        old = generate.model(self.directory, self.source)
        new = copy.deepcopy(old)
        new['nodes'] = [node for node in new['nodes'] if node['coordinate'] != 'org.example:b:2:native']
        changed = new['nodes'][0]
        changed['version'], changed['coordinate'] = '3', 'org.example:a:3'
        new['nodes'][1]['scope'] = 'shipped'
        added = copy.deepcopy(new['nodes'][1])
        added.update(coordinate='new:library:1', group='new', artifact='library', version='1')
        new['nodes'].append(added)
        diff = generate.changes(new, old)
        self.assertEqual(['new:library:1'], diff['added'])
        self.assertEqual(['org.example:b:2:native'], diff['removed'])
        self.assertEqual([{'before': 'org.example:a:1', 'after': 'org.example:a:3'}], diff['versions'])
        self.assertEqual(1, len(diff['scopes']))
        self.assertTrue(diff['edges_added'])
        self.assertTrue(diff['edges_removed'])

    def test_initial_snapshot(self):
        snapshot = generate.model(self.directory, self.source)
        self.assertTrue(generate.changes(snapshot, None)['baseline'])

    def test_render_escapes_script_data(self):
        snapshot = generate.model(self.directory, self.source)
        snapshot['collected_at'] = '2026-11-26T08:00:00+00:00'
        snapshot['nodes'][0]['artifact'] = '</script><script>alert(1)</script>'
        output = self.directory / 'site'
        with patch.object(generate, 'DATA', self.directory):
            generate.render(snapshot, None, output, {'repository': 'davido/gerrit-dependency-inventory'})
        page = (output / 'index.html').read_text()
        self.assertNotIn('</script><script>alert', page)
        self.assertIn('\\u003c/script', page)
        self.assertTrue((output / 'data' / generate.INPUTS[0]).exists())

    def test_render_is_independent_of_json_key_order(self):
        snapshot = generate.model(self.directory, self.source)
        snapshot['collected_at'] = '2026-11-26T08:00:00+00:00'
        reloaded = json.loads(generate.json_text(snapshot))
        with patch.object(generate, 'DATA', self.directory):
            generate.render(snapshot, None, self.directory / 'first', {'repository': 'davido/inventory'})
            generate.render(reloaded, None, self.directory / 'second', {'repository': 'davido/inventory'})
        self.assertEqual((self.directory / 'first/index.html').read_bytes(),
                         (self.directory / 'second/index.html').read_bytes())

    def test_publisher_remote_and_paths(self):
        self.assertEqual('davido/inventory', publish.remote_repository('git@github.com:davido/inventory.git'))
        self.assertEqual('davido/inventory', publish.remote_repository('https://github.com/davido/inventory'))
        self.assertIsNone(publish.remote_repository('git@review.example.org:davido/inventory.git'))
        self.assertTrue(publish.allowed('data/inventory.json'))
        self.assertFalse(publish.allowed('data-secret/token'))
        self.assertFalse(publish.allowed('notes.txt'))


if __name__ == '__main__':
    unittest.main()
