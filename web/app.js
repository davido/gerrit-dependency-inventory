'use strict';
const data = JSON.parse(document.getElementById('inventory').textContent);
const $ = id => document.getElementById(id);
const nodes = new Map(data.nodes.map(n => [n.coordinate, n]));
const state = { search: '', scope: 'all', group: '', sort: 'coordinate', descending: false, page: 0 };
const pageSize = 25;
function el(tag, text, className) { const node = document.createElement(tag); if (text !== undefined) node.textContent = text; if (className) node.className = className; return node; }
function link(text, href) { const a = el('a', text); a.href = href; return a; }
function metric(number, label, note) { const card = el('div', undefined, 'metric'); card.append(el('div', number, 'metric-number'), el('div', label, 'metric-label'), el('div', note, 'metric-note')); return card; }
const summary = data.summary;
$('metrics').append(metric(summary.maven, 'Maven artifacts', `${summary.edges} dependency edges`), metric(summary.shipped, 'Shipped artifacts', 'Packaged in the release WAR'), metric(summary.build_only, 'Build-only artifacts', 'In the graph; absent from the WAR'), metric(summary.source_built, 'Source-built JARs', 'Gerrit, JGit, and bundled code'));
const sourceLink = link(data.source.commit.slice(0, 12), `https://gerrit.googlesource.com/gerrit/+/${data.source.commit}`);
$('provenance').append(el('code', data.source.target), el('span', '·', 'sep'), sourceLink, el('span', '·', 'sep'), el('span', data.source.configuration), el('span', '·', 'sep'), el('span', `Bazel ${data.source.bazel_version}`), el('span', '·', 'sep'), el('span', `Collected ${data.collected_at.slice(0, 10)}`));
if (data.source.dirty) $('provenance').append(el('span', 'Tracked source edits included', 'badge build-only'));
$('scope-total').textContent = `${summary.maven} artifacts`;
for (const [scope, count] of [['shipped', summary.shipped], ['build-only', summary.build_only]]) { const bar = el('span', undefined, scope); bar.style.width = `${count / summary.maven * 100}%`; $('scope-bar').append(bar); }
for (const coord of data.jgit_core) $('jgit-list').append(el('div', coord, 'jgit-list-row'));
$('lockfile-note').textContent = `The resolver lockfile contains ${summary.lockfile} entries. Some belong to targets outside this release closure.`;
for (const warning of data.warnings) { const box = el('div', undefined, 'warning'); box.append(el('strong', 'Input SBOM finding.'), document.createTextNode(warning.message + ' '), el('code', warning.details.join(', '))); $('warnings').append(box); }
for (const group of [...new Set(data.nodes.map(n => n.group))].sort()) { const option = el('option', group); option.value = group; $('group').append(option); }
function showTab(name) { for (const tab of ['maven', 'source', 'changes']) { $(`view-${tab}`).hidden = tab !== name; $(`tab-${tab}`).setAttribute('aria-selected', String(tab === name)); } }
for (const button of document.querySelectorAll('[data-tab]')) button.addEventListener('click', () => showTab(button.dataset.tab));
function badge(scope) { return el('span', scope === 'shipped' ? 'Shipped' : 'Build-only', `badge ${scope}`); }
function renderTable() {
  const query = state.search.toLowerCase();
  const filtered = data.nodes.filter(n => (!query || n.coordinate.toLowerCase().includes(query)) && (!state.group || n.group === state.group) && (state.scope === 'all' || state.scope === 'jgit' && n.jgit_core || n.scope === state.scope));
  filtered.sort((a, b) => { let x = a[state.sort], y = b[state.sort]; if (Array.isArray(x)) { x = x.length; y = y.length; } let result = typeof x === 'number' ? x - y : String(x).localeCompare(String(y)); if (!result) result = a.coordinate.localeCompare(b.coordinate); return state.descending ? -result : result; });
  const pages = Math.max(1, Math.ceil(filtered.length / pageSize)); state.page = Math.min(state.page, pages - 1);
  $('maven-body').replaceChildren();
  for (const n of filtered.slice(state.page * pageSize, (state.page + 1) * pageSize)) {
    const row = el('tr'), name = el('td'); const button = el('button', n.artifact, 'artifact-link'); button.addEventListener('click', () => inspect(n.coordinate)); name.append(button); if (n.classifier) name.append(el('span', n.classifier, 'classifier')); name.append(el('div', n.group, 'artifact-group'));
    const scope = el('td'); scope.append(badge(n.scope)); row.append(name, el('td', n.version, 'mono'), scope, el('td', n.dependencies.length, 'numeric mono'), el('td', n.dependents.length, 'numeric mono')); $('maven-body').append(row);
  }
  if (!filtered.length) { const row = el('tr'), cell = el('td', 'No artifacts match these filters.', 'empty'); cell.colSpan = 5; row.append(cell); $('maven-body').append(row); }
  $('row-count').textContent = filtered.length ? `${state.page * pageSize + 1}–${Math.min((state.page + 1) * pageSize, filtered.length)} of ${filtered.length} artifacts` : '0 artifacts';
  $('page-number').textContent = `${state.page + 1} / ${pages}`; $('prev').disabled = state.page === 0; $('next').disabled = state.page === pages - 1;
}
$('search').addEventListener('input', event => { state.search = event.target.value; state.page = 0; renderTable(); });
for (const key of ['scope', 'group']) $(key).addEventListener('change', event => { state[key] = event.target.value; state.page = 0; renderTable(); });
$('reset').addEventListener('click', () => { Object.assign(state, { search: '', scope: 'all', group: '', page: 0 }); $('search').value = ''; $('scope').value = 'all'; $('group').value = ''; renderTable(); });
$('show-jgit').addEventListener('click', () => { showTab('maven'); state.scope = 'jgit'; state.group = ''; state.search = ''; state.page = 0; $('scope').value = 'jgit'; $('group').value = ''; $('search').value = ''; renderTable(); $('tab-maven').scrollIntoView({ behavior: 'smooth' }); });
for (const button of document.querySelectorAll('[data-sort]')) button.addEventListener('click', () => { state.descending = state.sort === button.dataset.sort ? !state.descending : false; state.sort = button.dataset.sort; state.page = 0; renderTable(); });
$('prev').addEventListener('click', () => { state.page--; renderTable(); }); $('next').addEventListener('click', () => { state.page++; renderTable(); });
function relationList(id, coordinates) { const container = $(id); container.replaceChildren(); if (!coordinates.length) container.append(el('p', 'None in the collected Maven graph.', 'empty')); for (const coord of coordinates) { const button = el('button', coord, 'relation-link'); button.addEventListener('click', () => inspect(coord)); container.append(button); } }
function inspect(coord) { const node = nodes.get(coord); if (!node) return; $('details').hidden = false; $('detail-title').textContent = coord; const list = el('dl', undefined, 'detail-fields'); for (const [label, value] of [['Scope', node.scope], ['Producer', node.label], ['SHA-256', node.sha256], ['JGit core', node.jgit_core ? 'Included' : 'Not in the core target closure']]) list.append(el('dt', label), el('dd', value)); $('detail-meta').replaceChildren(list); relationList('detail-deps', node.dependencies); relationList('detail-users', node.dependents); $('details').scrollIntoView({ behavior: 'smooth', block: 'start' }); }
$('close-details').addEventListener('click', () => { $('details').hidden = true; });
for (const node of data.source_built) { const row = el('tr'); row.append(el('td', node.name, 'mono'), el('td', node.origin), el('td', node.label, 'artifact-group')); $('source-body').append(row); }
const delta = data.changes, changeView = $('view-changes');
if (delta.baseline) { const note = el('div', undefined, 'baseline'); note.append(el('strong', 'Initial snapshot.'), el('p', 'The next changed snapshot will list added and removed artifacts, version updates, scope changes, and dependency-edge changes.')); changeView.append(note); }
else {
  const totals = el('div', undefined, 'change-summary'); for (const [name, count] of [['Added', delta.added.length], ['Removed', delta.removed.length], ['Version updates', delta.versions.length], ['Scope changes', delta.scopes.length]]) totals.append(el('span', `${name}: ${count}`)); changeView.append(totals);
  const groups = [['Added', delta.added], ['Removed', delta.removed], ['Version updates', delta.versions.map(v => `${v.before} → ${v.after}`)], ['Scope changes', delta.scopes.map(s => `${s.coordinate}: ${s.before} → ${s.after}`)], ['Edges added', delta.edges_added.map(e => e.join(' → '))], ['Edges removed', delta.edges_removed.map(e => e.join(' → '))]];
  for (const [title, items] of groups) { const section = el('div', undefined, 'change-section'); section.append(el('h3', `${title} (${items.length})`)); if (items.length) { const list = el('ul'); for (const item of items) list.append(el('li', item)); section.append(list); } else section.append(el('p', 'None.')); changeView.append(section); }
}
renderTable();
