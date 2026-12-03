import unittest

from sync_issue_state import public_parent, synchronize


class FakeGitHub:
    def __init__(self):
        self.writes = []
        self.private = True

    def request(self, method, path, body=None):
        if method == 'PATCH':
            self.writes.append((path, body))
            return {}
        if path == 'repos/owner/public':
            return {'private': False}
        if path == 'repos/owner/private':
            return {'private': self.private}
        if path.startswith('repos/owner/private/issues?'):
            return [{'number': 7, 'state': 'open', 'body': 'Private content\n### Public issue URL\n\nhttps://github.com/owner/public/issues/42\n'}]
        if path == 'repos/owner/public/issues/42':
            return {'state': 'closed'}
        raise AssertionError(path)


class SyncTests(unittest.TestCase):
    def test_default_is_read_only(self):
        api = FakeGitHub()
        result = synchronize(api, 'owner/public', 'owner/private')
        self.assertEqual(result[0]['to'], 'closed')
        self.assertEqual(api.writes, [])

    def test_only_private_state_is_written(self):
        api = FakeGitHub()
        synchronize(api, 'owner/public', 'owner/private', apply=True)
        self.assertEqual(api.writes, [('repos/owner/private/issues/7', {'state': 'closed'})])

    def test_public_destination_is_rejected(self):
        api = FakeGitHub()
        api.private = False
        with self.assertRaises(ValueError):
            synchronize(api, 'owner/public', 'owner/private', apply=True)
        self.assertFalse(api.writes)

    def test_arbitrary_links_cannot_choose_a_parent(self):
        for body in ('https://github.com/owner/public/issues/42',
                     '### Public issue URL\n\nhttps://github.com/other/repo/issues/42',
                     '### Public issue URL\n\n_No response_'):
            self.assertIsNone(public_parent(body, 'owner/public'))
