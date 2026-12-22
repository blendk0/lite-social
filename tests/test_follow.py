"""팔로워 분석: JSON · HTML · ZIP 파싱, 종류 판별(파일 이름 아님), 언팔로워 계산, 프로필 링크.
    python -m unittest discover -s tests   (social 폴더에서)
"""
import io
import json
import os
import sys
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from lsocial import follow  # noqa: E402

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures')


def fx(name):
    with open(os.path.join(FX, name), 'rb') as f:
        return f.read()


def one(sets):
    assert len(sets) == 1, sets
    return sets[0]


class Parse(unittest.TestCase):
    def test_json_followers_list(self):
        s = one(follow.parse_bytes(fx('ig_followers_1.json'), 'a.json'))
        self.assertEqual((s['source'], s['kind']), ('instagram', 'followers'))
        self.assertEqual(sorted(s['users']), ['alpha.one', 'bravo_2', 'charlie', 'fan.only'])
        self.assertEqual(s['users']['alpha.one'], 1700000001)

    def test_json_following_2025_title_format(self):
        s = one(follow.parse_bytes(fx('ig_following_2025.json'), 'x.json'))
        self.assertEqual(s['kind'], 'following')
        self.assertEqual(len(s['users']), 5)
        self.assertIn('echo__', s['users'])

    def test_json_following_old_value_format(self):
        s = one(follow.parse_bytes(fx('ig_following_old.json')))
        self.assertEqual((s['kind'], sorted(s['users'])), ('following', ['alpha.one', 'delta.x']))

    def test_kind_from_content_not_filename(self):
        # 이름이 followers 라도 내용이 팔로잉이면 팔로잉
        s = one(follow.parse_bytes(fx('ig_following_old.json'), 'followers_1.json'))
        self.assertEqual(s['kind'], 'following')

    def test_unneeded_files_ignored(self):
        self.assertEqual(follow.parse_bytes(fx('ig_close_friends.json'), 'close_friends.json'), [])
        self.assertEqual(follow.parse_bytes(fx('notes.json'), 'personal.json'), [])

    def test_threads_json(self):
        a = one(follow.parse_bytes(fx('threads_followers.json')))
        b = one(follow.parse_bytes(fx('threads_following.json')))
        self.assertEqual((a['source'], a['kind'], b['kind']), ('threads', 'followers', 'following'))

    def test_html_old_and_safe(self):
        s = one(follow.parse_bytes(fx('ig_followers_1.html'), 'f.html'))
        self.assertEqual(s['kind'], 'followers')
        # explore · javascript: · 다른 도메인 링크는 계정이 아님, 스크립트 글자는 제목에 안 섞임
        self.assertEqual(sorted(s['users']), ['alpha.one', 'bravo_2', 'charlie'])

    def test_html_korean_2025(self):
        s = one(follow.parse_bytes(fx('ig_following_ko_2025.html'), 'g.html'))
        self.assertEqual((s['kind'], sorted(s['users'])), ('following', ['alpha.one', 'delta.x', 'zulu.9']))

    def test_html_unknown_title(self):
        html = b'<html><title>Something</title><a href="https://www.instagram.com/aa.bb">aa.bb</a></html>'
        self.assertEqual(one(follow.parse_bytes(html, 'u.html'))['kind'], 'unknown')

    def test_bad_inputs(self):
        with self.assertRaises(follow.ParseError):
            follow.parse_bytes(b'{"broken": ', 'b.json')
        with self.assertRaises(follow.ParseError):
            follow.parse_bytes(b'\x00\x01binary', 'b.bin')
        with self.assertRaises(follow.ParseError):
            follow.parse_bytes(b'PK\x03\x04garbage', 'b.zip')
        self.assertEqual(follow.parse_bytes(b'<html><title>Followers</title></html>'), [])

    def test_size_limit(self):
        old = follow.MAX_FILE
        follow.MAX_FILE = 100
        try:
            with self.assertRaises(follow.ParseError):
                follow.parse_bytes(b'[' + b' ' * 200 + b']', 'big.json')
        finally:
            follow.MAX_FILE = old


def make_zip(entries, compress=zipfile.ZIP_DEFLATED):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compress) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    buf.seek(0)
    return buf


class Zip(unittest.TestCase):
    def test_zip_full_export(self):
        z = make_zip({
            'connections/followers_and_following/followers_1.json': fx('ig_followers_1.json'),
            'connections/followers_and_following/following.json': fx('ig_following_2025.json'),
            'connections/followers_and_following/close_friends.json': fx('ig_close_friends.json'),
            'your_instagram_activity/threads/followers.json': fx('threads_followers.json'),
            'your_instagram_activity/threads/following.json': fx('threads_following.json'),
            'media/posts/202401/photo.jpg': b'\xff\xd8\xff' + b'0' * 100,
            'connections/followers_and_following/nested.zip': make_zip({'x.json': b'[]'}).getvalue(),
        })
        sets, skipped = follow.parse_any(z, 'export.zip', len(z.getvalue()))
        kinds = sorted((s['source'], s['kind']) for s in sets)
        self.assertEqual(kinds, [('instagram', 'followers'), ('instagram', 'following'),
                                 ('threads', 'followers'), ('threads', 'following')])
        self.assertEqual(skipped, [])

    def test_zip_bomb_entry_skipped(self):
        bomb = b'[' + b' ' * (5 * 1024 * 1024) + b']'          # 압축률 수천 배
        z = make_zip({'connections/followers_and_following/followers_1.json': bomb})
        sets, skipped = follow.parse_any(z, 'b.zip', len(z.getvalue()))
        self.assertEqual(sets, [])
        self.assertTrue(skipped and '압축률' in skipped[0])

    def test_zip_entry_over_limit(self):
        old = follow.MAX_FILE
        follow.MAX_FILE = 1000
        try:
            z = make_zip({'connections/followers_and_following/following.json': b'{"a":"' + b'x' * 2000 + b'"}'},
                         zipfile.ZIP_STORED)
            sets, skipped = follow.parse_any(z, 'c.zip', len(z.getvalue()))
            self.assertEqual(sets, [])
            self.assertIn('50 MB', skipped[0])
        finally:
            follow.MAX_FILE = old


class Compare(unittest.TestCase):
    def test_unfollowers_and_counts(self):
        sets = follow.to_wire(follow.parse_bytes(fx('ig_followers_1.json')) + follow.parse_bytes(fx('ig_following_2025.json')))
        r = follow.compare(sets)['instagram']
        self.assertEqual((r['followers'], r['following'], r['mutual'], r['fans']), (4, 5, 3, 1))
        self.assertEqual([x['username'] for x in r['not_back']], ['delta.x', 'echo__'])
        self.assertEqual(r['not_back'][0]['url'], 'https://www.instagram.com/delta.x/')
        self.assertEqual(r['not_back'][0]['followed_at'], 1710000004)

    def test_html_pair(self):
        sets = follow.to_wire(follow.parse_bytes(fx('ig_followers_1.html')) + follow.parse_bytes(fx('ig_following_ko_2025.html')))
        r = follow.compare(sets)['instagram']
        self.assertEqual([x['username'] for x in r['not_back']], ['delta.x', 'zulu.9'])

    def test_sources_separate_and_missing(self):
        sets = follow.to_wire(follow.parse_bytes(fx('threads_followers.json')) + follow.parse_bytes(fx('threads_following.json'))
                              + follow.parse_bytes(fx('ig_followers_1.json')))
        r = follow.compare(sets)
        self.assertEqual([x['username'] for x in r['threads']['not_back']], ['th.two'])
        self.assertEqual(r['instagram']['missing'], ['following'])
        self.assertNotIn('not_back', r['instagram'])

    def test_unknown_assigned_by_user_and_bad_names_dropped(self):
        sets = [{'source': 'instagram', 'kind': 'followers', 'users': [['a.b', None], ['<script>', 1], ['x/../y', None]]},
                {'source': 'evil', 'kind': 'following', 'users': [['a.b', None], ['c_d', 5], ['javascript:alert(1)', None]]}]
        r = follow.compare(json.loads(json.dumps(sets)))['instagram']
        self.assertEqual([x['username'] for x in r['not_back']], ['c_d'])


class Links(unittest.TestCase):
    def test_profile_url(self):
        self.assertEqual(follow.profile_url('@Alpha.One'), 'https://www.instagram.com/alpha.one/')
        for bad in ('', 'a b', '../etc', 'a/b', 'x' * 31, '.a', 'a.', 'a..b', 'javascript:alert(1)', 'evil.com/x', None):
            with self.assertRaises(ValueError, msg=bad):
                follow.profile_url(bad)

    def test_href_parse(self):
        f = follow.user_from_href
        self.assertEqual(f('https://www.instagram.com/_u/abc.d'), ('abc.d', 'instagram'))
        self.assertEqual(f('https://instagram.com/abc/'), ('abc', 'instagram'))
        self.assertEqual(f('https://www.threads.net/@th_x'), ('th_x', 'threads'))
        self.assertEqual(f('https://www.instagram.com/p/XYZ/'), (None, None))
        self.assertEqual(f('https://www.instagram.com.evil.com/abc'), (None, None))
        self.assertEqual(f('javascript:alert(1)'), (None, None))


if __name__ == '__main__':
    unittest.main()
