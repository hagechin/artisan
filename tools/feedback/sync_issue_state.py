"""Mirror public issue state to linked private details. Never write to public issues."""

import argparse
import json
import re
import subprocess


def public_parent(body: str, public_repo: str) -> int | None:
    field = re.search(r'^### Public issue URL[^\n]*\n+([^\n]+)', body or '', re.MULTILINE)
    if field is None:
        return None
    match = re.fullmatch(r'https://github\.com/' + re.escape(public_repo) + r'/issues/([1-9][0-9]*)/?(?:#[^\s]*)?',
                         field[1].strip(), re.IGNORECASE)
    return int(match[1]) if match else None


class GitHub:
    def request(self, method: str, endpoint: str, body: dict | None = None):
        args = ['gh', 'api', '--hostname', 'github.com', '--method', method, endpoint]
        if body is not None:
            args += ['--input', '-']
        result = subprocess.run(args, input=json.dumps(body) if body is not None else None,
                                text=True, capture_output=True, timeout=60, check=False)
        if result.returncode:
            raise RuntimeError(f'GitHub API request failed: {method} {endpoint}')
        return json.loads(result.stdout)


def synchronize(api, public_repo: str, private_repo: str, *, apply: bool = False) -> list[dict]:
    for repo in (public_repo, private_repo):
        if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo) or any(part in ('.', '..') for part in repo.split('/')):
            raise ValueError('Use an owner/repository name.')
    if public_repo.casefold() == private_repo.casefold():
        raise ValueError('Use separate public and private repositories.')
    if api.request('GET', f'repos/{public_repo}')['private']:
        raise ValueError('The source repository must be public.')
    if not api.request('GET', f'repos/{private_repo}')['private']:
        raise ValueError('The destination repository must be private.')
    changes, cache, page = [], {}, 1
    while True:
        issues = api.request('GET', f'repos/{private_repo}/issues?state=all&per_page=100&page={page}')
        for issue in issues:
            parent = public_parent(issue.get('body', ''), public_repo)
            if not parent or 'pull_request' in issue:
                continue
            if parent not in cache:
                cache[parent] = api.request('GET', f'repos/{public_repo}/issues/{parent}')
            public = cache[parent]
            if 'pull_request' in public or public.get('state') not in ('open', 'closed') or public['state'] == issue['state']:
                continue
            change = {'private_issue': issue['number'], 'public_issue': parent,
                      'from': issue['state'], 'to': public['state'], 'applied': apply}
            if apply:
                api.request('PATCH', f'repos/{private_repo}/issues/{issue["number"]}', {'state': public['state']})
            changes.append(change)
        if len(issues) < 100:
            break
        page += 1
    return changes


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--public-repo', default='hagechin/artisan')
    parser.add_argument('--private-repo', required=True)
    parser.add_argument('--apply', action='store_true', help='Apply private state changes; otherwise only preview.')
    args = parser.parse_args()
    print(json.dumps(synchronize(GitHub(), args.public_repo, args.private_repo, apply=args.apply), indent=2))
