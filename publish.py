#!/usr/bin/env python3
"""Validate, commit and push the inventory; Pages deploys through GitHub Actions."""
import argparse
from pathlib import Path
import re
import subprocess
import sys

import generate

ROOT = Path(__file__).resolve().parent
PATHS = ['.gitignore', '.github', 'LICENSE', 'README.md', 'config.json',
         'generate.py', 'publish.py', 'web', 'tests', 'data']


def run(args, capture=False, check=True):
    return subprocess.run(args, cwd=ROOT, check=check, text=True,
                          stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.PIPE if capture else None)


def allowed(path):
    return any(path == root or path.startswith(root + '/') for root in PATHS)


def remote_repository(url):
    match = re.fullmatch(r'(?:git@github\.com:|https://github\.com/)([^/]+/[^/]+?)(?:\.git)?', url)
    return match.group(1) if match else None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--init', action='store_true', help='Create the public GitHub repository and enable Pages')
    parser.add_argument('--dry-run', action='store_true', help='Validate without committing, pushing or changing GitHub')
    parser.add_argument('--message', default='Refresh dependency inventory')
    args = parser.parse_args(argv)
    config = generate.read_json(ROOT / 'config.json')
    repository, branch = config['repository'], config['branch']
    generate.require(re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository), 'Invalid GitHub repository')
    current = run(['git', 'branch', '--show-current'], True).stdout.strip()
    generate.require(current == branch, f'Publish from {branch}; current branch is {current}')
    run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v'])
    run([sys.executable, 'generate.py', '--render-only'])
    for path in (ROOT / 'data').iterdir():
        if path.is_file() and path.suffix in ('.json', '.tsv', '.txt'):
            text = path.read_text()
            generate.require(not re.search(r'/Users/|/home/[^/]+/|x-buildbuddy-api-key|Authorization: (?:Basic|Bearer)', text, re.I),
                             'Private path or credential marker in ' + str(path.relative_to(ROOT)))
    staged = run(['git', 'diff', '--cached', '--name-only', '-z'], True).stdout.split('\0')
    generate.require(all(allowed(path) for path in staged if path), 'Unrelated staged files; unstage them before publishing')
    remote = run(['git', 'remote', 'get-url', 'origin'], True, check=False)
    if remote.returncode == 0:
        generate.require(remote_repository(remote.stdout.strip()) == repository, 'origin does not match config.json')
    else:
        generate.require(args.init or args.dry_run, 'No origin; run publish.py --init once')
    if args.dry_run:
        print(f'Validated. Would commit the inventory and push {repository}:{branch}.')
        if args.init:
            print('Would create the public repository if absent and enable GitHub Actions Pages.')
        return 0
    if args.init:
        existing = run(['gh', 'api', f'repos/{repository}', '--jq', '.full_name'], True, check=False)
        if existing.returncode:
            generate.require('404' in existing.stderr, 'Cannot inspect GitHub repository: ' + existing.stderr.strip())
            run(['gh', 'repo', 'create', repository, '--public', '--description',
                 "Gerrit's Maven dependency closure, packaging scopes and dependency changes",
                 '--homepage', f'https://{repository.split("/")[0]}.github.io/{repository.split("/")[1]}/'])
        if remote.returncode:
            run(['git', 'remote', 'add', 'origin', f'git@github.com:{repository}.git'])
    run(['git', 'add', '--', *PATHS])
    if run(['git', 'diff', '--cached', '--quiet'], check=False).returncode:
        run(['git', 'commit', '-m', args.message])
    run(['git', 'push', '--set-upstream', 'origin', branch])
    if args.init:
        pages = run(['gh', 'api', f'repos/{repository}/pages', '--jq', '.build_type'], True, check=False)
        if pages.returncode:
            generate.require('404' in pages.stderr, 'Cannot inspect Pages settings: ' + pages.stderr.strip())
            run(['gh', 'api', '--method', 'POST', f'repos/{repository}/pages', '-f', 'build_type=workflow'])
        elif pages.stdout.strip() != 'workflow':
            run(['gh', 'api', '--method', 'PUT', f'repos/{repository}/pages', '-f', 'build_type=workflow'])
        run(['gh', 'workflow', 'run', 'pages.yml', '--repo', repository, '--ref', branch])
    print(f'Pushed. Deployment: https://github.com/{repository}/actions')
    print(f'Report: https://{repository.split("/")[0]}.github.io/{repository.split("/")[1]}/')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print('publish:', error, file=sys.stderr)
        sys.exit(1)
