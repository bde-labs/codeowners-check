import contextlib
import io
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from codeowners_check import __main__ as app


class CheckerTests(unittest.TestCase):
    def run_cli(self, *args, data=None):
        return subprocess.run([sys.executable, '-B', '-m', 'codeowners_check', *args], input=data, capture_output=True)

    def parse(self, text, host='github', roster=None):
        with patch.object(app, 'read_bytes', return_value=(text.encode(), text)):
            return app.parse('fixture', host, roster, 'lint')

    def resolve(self, text, path, host='github', roster=None):
        return app.resolve(self.parse(text, host, roster)[2], path)

    def sample(self, expected, status, *args):
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, status, result.stderr)
        self.assertEqual(result.stdout, Path('samples/expected_' + expected + '.txt').read_bytes())
        self.assertEqual(result.stderr, b'')

    def test_lint_github_unsupported(self):
        self.sample('divergence_lint', 0, 'lint', 'samples/divergence.codeowners', '--host', 'github')
        self.sample('github_lint', 1, 'lint', 'samples/github_lint_errors.codeowners', '--host', 'github', '--location', 'docs', '--also-present', '.github')

    def test_lint_invalid_owner_and_pattern(self):
        findings = self.parse('***/*.py @valid\n* bad\n')[1]
        self.assertEqual([x[1] for x in findings], ['invalid-pattern', 'invalid-owner'])
        self.assertIn('Did you mean **/*.py?', findings[0][3])
        self.assertEqual(self.resolve('* @valid bad\n', 'x')[0], [])

    def test_location_and_size(self):
        for host, location, present, expected in [('github', 'docs', 'root,.github,docs', '.github, root'), ('gitlab', '.gitlab', 'docs,root', 'root, docs')]:
            r = self.run_cli('lint', '-', '--host', host, '--location', location, '--also-present', present, data=b'')
            self.assertEqual(r.returncode, 0)
            self.assertIn(expected.encode(), r.stdout)
        for size, status in [(3000000, 1), (2999999, 0)]:
            r = self.run_cli('lint', '-', '--host', 'github', data=b'#' + b'a' * (size - 1))
            self.assertEqual(r.returncode, status)

    def test_github_anchoring(self):
        text = 'apps/ @one\n/apps/ @two\n**/readme @three\na/**/z @four\n'
        for path, owner in [('x/apps/y', '@one'), ('apps/y', '@two'), ('readme', '@three'), ('a/z', '@four'), ('a/b/c/z', '@four')]:
            self.assertEqual(self.resolve(text, path)[0], [owner])

    def test_github_empty_owner_exception(self):
        self.sample('github_rules', 0, 'owners', 'samples/github_rules.codeowners', '--paths', 'samples/github_rules_paths.txt', '--host', 'github', '--roster', 'samples/roster.json')

    def test_gitlab_sections_defaults(self):
        self.sample('gitlab_lint', 1, 'lint', 'samples/gitlab_sections.codeowners', '--host', 'gitlab')
        self.sample('gitlab_sections', 0, 'owners', 'samples/gitlab_sections.codeowners', '--paths', 'samples/gitlab_sections_paths.txt', '--host', 'gitlab')
        text = '^[Name] @one\na/\n[name][2] @two\nb/ # ignored words\n[broken\nc/ @@owner\n'
        findings = self.parse(text, 'gitlab')[1]
        self.assertEqual([x[1] for x in findings], ['inline-comment', 'unparsable-section'])
        self.assertEqual(self.resolve(text, 'a/x', 'gitlab')[0], ['@one'])
        self.assertEqual(self.resolve(text, 'b/x', 'gitlab')[0], ['@two'])
        self.assertEqual(self.resolve(text, 'c/x', 'gitlab')[0], ['@@owner'])

    def test_gitlab_inline_hash_preserves_owners(self):
        text = '[Sec] @def1 # note @def2\nfile @one # @two\nfallback/\n'
        findings = self.parse(text, 'gitlab')[1]
        self.assertEqual([x[1] for x in findings], ['inline-comment', 'inline-comment'])
        self.assertEqual(self.resolve(text, 'file', 'gitlab')[0], ['@one', '@two'])
        self.assertEqual(self.resolve(text, 'fallback/x', 'gitlab')[0], ['@def1', '@def2'])
        self.assertEqual(self.resolve('file @one # @two\n', 'file', 'github')[0], ['@one'])
        old = self.parse('file @one # @two\n', 'gitlab')
        new = self.parse('file # @two\n', 'gitlab')
        with patch.object(app, 'parse', side_effect=[old, new]), patch.object(app, 'paths_file', return_value=['file']), patch.object(sys, 'argv', ['checker', 'diff', 'old', 'new', '--paths', 'paths', '--host', 'gitlab']), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(app.main(), 0)
        self.assertNotIn('owner-loss', output.getvalue())
        self.assertIn('removed=@one', output.getvalue())

    def test_gitlab_trailing_globstar_one_level(self):
        text = '/build/** @build\n'
        self.assertEqual(self.resolve(text, 'build/x', 'gitlab')[0], ['@build'])
        self.assertEqual(self.resolve(text, 'build/x/y', 'gitlab')[0], [])
        for host in ('github', 'gitlab'):
            for path, expected in [('a/x', []), ('a/x/y', ['@build']), ('a/x/y/z', ['@build'])]:
                with self.subTest(host=host, path=path):
                    self.assertEqual(self.resolve('/a/**/ @build\n', path, host)[0], expected)
                    self.assertEqual(self.resolve('/a/**/**/ @build\n', path, host)[0], expected)

    def test_gitlab_consecutive_globstars_recursive(self):
        for pat in ('/docs/**/**', '/docs/**/**/**'):
            text = pat + ' @docs-team\n'
            for path, expected in [
                ('docs', []),
                ('docs/index.md', ['@docs-team']),
                ('docs/api/index.md', ['@docs-team']),
                ('docs/api/v1/index.md', ['@docs-team']),
                ('other/docs/api/index.md', []),
            ]:
                with self.subTest(pat=pat, path=path):
                    self.assertEqual(self.resolve(text, path, 'gitlab')[0], expected)
        for path, expected in [('docs/api/index.md', ['@docs-team']), ('pkg/docs/api/index.md', ['@docs-team'])]:
            with self.subTest(unanchored=path):
                self.assertEqual(self.resolve('docs/**/** @docs-team\n', path, 'gitlab')[0], expected)
        self.assertEqual(self.resolve('/** @root\n', 'a', 'gitlab')[0], ['@root'])
        self.assertEqual(self.resolve('/** @root\n', 'a/b', 'gitlab')[0], [])
        for path in ('a', 'a/b', 'a/b/c'):
            self.assertEqual(self.resolve('/**/** @all\n', path, 'gitlab')[0], ['@all'])
            self.assertEqual(self.resolve('**/** @all\n', path, 'gitlab')[0], ['@all'])
        self.assertEqual(self.resolve('/**/**/ @dirs\n', 'a', 'gitlab')[0], [])
        self.assertEqual(self.resolve('/**/**/ @dirs\n', 'a/b', 'gitlab')[0], ['@dirs'])
        self.assertEqual(self.resolve('/**/**/ @dirs\n', 'a/b/c', 'gitlab')[0], ['@dirs'])

    def test_gitlab_exclusions(self):
        text = '[One] @one\ndocs/\n!docs/my\\ guide.md\ndocs/my\\ guide.md @two\n[Two] @other\ndocs/\n'
        self.assertEqual(self.resolve(text, 'docs/my guide.md', 'gitlab')[0], ['@other'])
        self.assertEqual(self.resolve(text, 'docs/other', 'gitlab')[0], ['@one', '@other'])
        result = self.run_cli('lint', '-', '--host', 'gitlab', data=b'!*** @owner\n')
        self.assertEqual(result.returncode, 1)
        self.assertIn(b'invalid-pattern error:', result.stdout)
        self.assertIn(b'Did you mean **?', result.stdout)

    def test_cross_host_divergence_table(self):
        for host in ('github', 'gitlab'):
            self.sample('divergence_' + host, 0, 'owners', 'samples/divergence.codeowners', '--paths', 'samples/divergence_paths.txt', '--host', host)

    def test_diff_owner_loss(self):
        self.sample('diff', 1, 'diff', 'samples/diff_old.codeowners', 'samples/diff_new.codeowners', '--paths', 'samples/diff_paths.txt', '--host', 'github')
        old = self.parse('[Name] @one\nfile\n', 'gitlab')
        new = self.parse('^[Name] @one\nfile\n', 'gitlab')
        with patch.object(app, 'parse', side_effect=[old, new]), patch.object(app, 'paths_file', return_value=['file']), patch.object(sys, 'argv', ['checker', 'diff', 'old', 'new', '--paths', 'paths', '--host', 'gitlab']), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(app.main(), 1)
        self.assertIn('owner-loss error', output.getvalue())
        self.assertIn('self-owner-missing warn', output.getvalue())

    def test_cli_exit_codes(self):
        self.assertEqual(self.run_cli('lint', '-', '--host', 'github', data=b'* @one\n').returncode, 0)
        self.assertEqual(self.run_cli('lint', '-', '--host', 'github', data=b'* bad\n').returncode, 1)
        self.assertEqual(self.run_cli('lint', '-', '--host', 'github', data=b'\x00').returncode, 2)
        self.assertEqual(self.run_cli('owners', 'samples/diff_old.codeowners', '--paths', 'samples/diff_paths.txt', '--host', 'github').returncode, 0)
        self.assertEqual(self.run_cli('owners', 'missing', '--paths', 'samples/diff_paths.txt', '--host', 'github').returncode, 2)
        self.assertEqual(self.run_cli('diff', 'samples/diff_old.codeowners', 'samples/diff_old.codeowners', '--paths', 'samples/diff_paths.txt', '--host', 'github').returncode, 0)
        self.assertEqual(self.run_cli('diff', 'samples/diff_old.codeowners', 'samples/diff_new.codeowners', '--paths', 'samples/diff_paths.txt', '--host', 'github').returncode, 1)
        self.assertEqual(self.run_cli('diff', 'missing', 'samples/diff_new.codeowners', '--paths', 'samples/diff_paths.txt', '--host', 'github').returncode, 2)
        with patch.object(app, 'read_bytes', return_value=(b'#' * 3000000, '#' * 3000000)), patch.object(app, 'paths_file', return_value=['x']), patch.object(sys, 'argv', ['checker', 'owners', 'large', '--paths', 'paths', '--host', 'github']), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(app.main(), 1)

    def test_cli_missing_and_invalid_options(self):
        cases = [(), ('lint',), ('lint', 'x'), ('owners', 'x', '--paths', 'x'), ('diff', 'x', 'y', '--paths', 'x'), ('owners', '--paths', 'x', '--host', 'github'), ('diff', '--paths', 'x', '--host', 'github'), ('owners', 'x', '--host', 'github'), ('diff', 'x', 'y', '--host', 'github'), ('diff', 'x', '--paths', 'x', '--host', 'github'), ('lint', '-', '--host', 'github', '--also-present', 'root'), ('lint', '-', '--host', 'github', '--location', '.gitlab'), ('lint', '-', '--host', 'github', '--location', 'root', '--also-present', ','), ('lint', '-', '--host', 'github', '--roster', 'samples/divergence.codeowners')]
        for args in cases:
            with self.subTest(args=args):
                self.assertEqual(self.run_cli(*args, data=b'').returncode, 2)
        for data in (b'\xff', b'\x00'):
            self.assertEqual(self.run_cli('lint', '-', '--host', 'github', data=data).returncode, 2)
        for text in ('', '# comment\n', '../x', 'x//y', '//x', 'x/', 'x\\y', './', 'x/./y', 'x\x01'):
            with patch.object(app, 'read_bytes', return_value=(text.encode(), text)):
                with self.assertRaises(ValueError):
                    app.paths_file('paths')

    def test_email_owner_validation_dynamic(self):
        good = 'dev' + '@' + 'example.test'
        for owner in (good, 'a+b' + '@' + 'sub.example.test'):
            self.assertTrue(app.valid_owner(owner, 'github'))
            self.assertTrue(app.valid_owner(owner, 'gitlab'))
        for owner in ('.dev' + '@' + 'example.test', 'dev' + '@' + '-example.test', 'a..b' + '@' + 'example.test', 'dev' + '@' + 'local'):
            self.assertFalse(app.valid_owner(owner, 'github'))

    def test_pattern_fail_closed_allowlist(self):
        for pattern in ('a**b', '/', 'a//b', 'a\\x', 'a\\', 'a%'):
            for host in ('github', 'gitlab'):
                with self.subTest(pattern=pattern, host=host):
                    self.assertEqual(app.pattern_error(pattern, host)[0], 'invalid-pattern')


if __name__ == '__main__':
    unittest.main()
