import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path


Finding = tuple[int, str, str, str]
Rule = tuple[re.Pattern[str], list[str], int, bool]
Resolution = tuple[list[str], list[str], list[str], list[str]]


@dataclass
class Section:
    name: str
    required: bool = True
    defaults: list[str] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)


def read_bytes(path: str) -> tuple[bytes, str]:
    try:
        raw = sys.stdin.buffer.read() if path == '-' else Path(path).read_bytes()
        if b'\x00' in raw:
            raise ValueError('NUL byte in input')
        return raw, raw.decode('utf-8', errors='strict')
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError('cannot read ' + path + ': ' + str(exc)) from exc


def lines(text: str) -> list[str]:
    parts = text.split('\n')
    if parts[-1] == '':
        parts.pop()
    return [part[:-1] if part.endswith('\r') else part for part in parts]


def roster_file(path: str | None) -> set[str] | None:
    if path is None:
        return None
    _, text = read_bytes(path)
    try:
        data = json.loads(text)
        if (not isinstance(data, dict) or set(data) != {'owners'} or
                not isinstance(data['owners'], list) or
                any(not isinstance(x, str) or not x for x in data['owners'])):
            raise ValueError('expected an owners list of non-empty strings')
        return {x.lower() for x in data['owners']}
    except (ValueError, TypeError) as exc:
        raise ValueError('invalid roster: ' + str(exc)) from exc


def paths_file(path: str) -> list[str]:
    _, text = read_bytes(path)
    result = []
    for line in lines(text):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        p = line[2:] if line.startswith('./') else line[1:] if line.startswith('/') else line
        if (not p or p.endswith('/') or '//' in line or '\\' in p or
                any(part in ('.', '..') for part in p.split('/')) or
                any(ord(c) < 32 or ord(c) == 127 for c in p)):
            raise ValueError('invalid path: ' + line)
        result.append(p)
    if not result:
        raise ValueError('paths list is empty')
    return result


def valid_owner(owner: str, host: str) -> bool:
    if '@' in owner and not owner.startswith('@'):
        if owner.count('@') != 1:
            return False
        local, domain = owner.split('@')
        labels = domain.split('.')
        return bool(re.fullmatch(r'[A-Za-z0-9._%+-]+', local) and not local.startswith('.')
                    and not local.endswith('.') and '..' not in local and len(labels) >= 2
                    and re.fullmatch(r'[A-Za-z]{2,}', labels[-1])
                    and all(re.fullmatch(r'[A-Za-z0-9-]+', x) and not x.startswith('-')
                            and not x.endswith('-') for x in labels))
    if host == 'github':
        org = r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?'
        team = r'[A-Za-z0-9_](?:[A-Za-z0-9_-]*[A-Za-z0-9_])?'
        return bool(re.fullmatch('@' + org + '(?:/' + team + ')?', owner) and '--' not in owner.split('/')[0])
    if re.fullmatch(r'@@(?:developer|developers|maintainer|maintainers|owner|owners)', owner, re.I):
        return True
    if not owner.startswith('@'):
        return False
    return all(re.fullmatch(r'[A-Za-z0-9_](?:[A-Za-z0-9_.-]*[A-Za-z0-9_-])?', x) and '..' not in x for x in owner[1:].split('/'))


def pattern_parts(line: str) -> tuple[str, str]:
    i = 0
    while i < len(line):
        if line[i] == '\\' and i + 1 < len(line):
            i += 2
        elif line[i] in ' \t':
            break
        else:
            i += 1
    return line[:i], line[i:].strip(' \t')


def pattern_error(pat: str, host: str) -> tuple[str, str, str] | None:
    if '***' in pat:
        return 'invalid-pattern', 'error', "pattern '%s' contains '***'; Did you mean %s?" % (pat, re.sub(r'\*{3,}', '**', pat))
    if host == 'github':
        if pat.startswith('!'):
            return 'unsupported-negation', 'warn', "leading '!' negation in '%s' does not work on GitHub (exact handling, skipped or literal, is undocumented; skipping line)" % pat
        if '[' in pat or ']' in pat:
            return 'unsupported-bracket', 'warn', "bracket character range in '%s' does not work on GitHub (exact handling, skipped or literal, is undocumented; skipping line)" % pat
        if pat.startswith('\\#'):
            return 'unsupported-hash-escape', 'warn', "escaped leading '\\#' in '%s' does not work on GitHub (exact handling, skipped or literal, is undocumented; skipping line)" % pat.replace('\\', '\\\\')
    invalid = not pat or pat == '/' or '//' in pat
    i = 0
    while i < len(pat):
        c = pat[i]
        if c == '\\':
            if i + 1 >= len(pat) or pat[i + 1] not in (' ',) + (('#',) if host == 'gitlab' else ()):
                invalid = True
            i += 2
        else:
            if not re.fullmatch(r'[A-Za-z0-9/._+\-:@*?]', c):
                invalid = True
            i += 1
    if any('**' in segment and segment != '**' for segment in pat.split('/')):
        invalid = True
    return ('invalid-pattern', 'error', "invalid pattern '%s'" % pat) if invalid else None


def compile_pattern(pat: str, host: str) -> re.Pattern[str]:
    directory = pat.endswith('/')
    core = pat[:-1] if directory else pat
    anchored = '/' in core if host == 'github' else core.startswith('/')
    body = core.lstrip('/')
    raw_segs = body.split('/')
    trailing = raw_segs[-1] == '**'
    head_segs = raw_segs[:-1] if trailing else raw_segs
    segs: list[str] = []
    for seg in head_segs:
        if seg != '**' or not segs or segs[-1] != '**':
            segs.append(seg)
    prefix = r'\A' if anchored or (segs and segs[0] == '**') else r'\A(?:.*/)?'
    if not segs:
        if directory:
            return re.compile(prefix + r'.+/.+\Z')
        return re.compile((r'\A.+\Z' if host == 'github' else prefix + r'[^/]+\Z'))
    def segment(s: str) -> str:
        out = ''
        i = 0
        while i < len(s):
            if s[i] == '\\':
                i += 1
                out += re.escape(s[i])
            elif s[i] == '*':
                out += '[^/]+' if s == '*' else '[^/]*'
            elif s[i] == '?':
                out += '[^/]'
            else:
                out += re.escape(s[i])
            i += 1
        return out
    expr = ''
    for i, seg in enumerate(segs):
        if seg == '**':
            expr += r'(?:.*/)?'
        else:
            if i and segs[i-1] != '**':
                expr += '/'
            expr += segment(seg)
            if i + 1 < len(segs) and segs[i+1] == '**':
                expr += '/'
    if directory and trailing:
        expr += r'[^/]+/.+' if segs[-1] == '**' else r'/.+/.+'
    elif directory:
        expr += r'/.+'
    elif trailing:
        if segs[-1] == '**':
            expr += r'[^/]+'
        else:
            expr += r'/.+' if host == 'github' else r'/[^/]+'
    elif '*' not in segs[-1] and '?' not in segs[-1]:
        expr += r'(?:/.*)?'
    return re.compile(prefix + expr + r'\Z')


def parse(path: str, host: str, roster: set[str] | None, mode: str) -> tuple[str, list[Finding], list[Section]]:
    raw, text = read_bytes(path)
    display = '<stdin>' if path == '-' else path
    findings: list[Finding] = []
    sections = [Section('')]
    active = sections[0]
    def add(n: int, check: str, level: str, message: str) -> None:
        findings.append((n, check, level, message))
    if host == 'github' and len(raw) >= 3000000:
        add(0, 'file-too-large', 'error', 'file is at least 3 MB')
        return display, findings, sections
    def owners(words: list[str], n: int) -> tuple[list[str], bool]:
        usable = []
        bad = False
        for word in words:
            if not valid_owner(word, host):
                expected = '@user, @org/team, or email' if host == 'github' else 'a GitLab owner or email'
                add(n, 'invalid-owner', 'error', "Invalid owner '%s': expected %s" % (word, expected))
                bad = True
            elif roster is not None and word.lower() not in roster:
                add(n, 'unknown-owner', 'warn', "Unknown owner '%s': not found in roster" % word)
            else:
                usable.append(word)
        return usable, bad
    def strip_comment(words: list[str], n: int) -> list[str]:
        if not any(w.startswith('#') for w in words):
            return words
        idx = next(i for i, w in enumerate(words) if w.startswith('#'))
        if host == 'gitlab':
            add(n, 'inline-comment', 'warn', 'inline comment is not supported on GitLab')
            return words[:idx] + [w for w in words[idx:] if valid_owner(w, host)]
        return words[:idx]
    for n, original in enumerate(lines(text), 1):
        line = original.strip(' \t')
        if not line or line.startswith('#'):
            continue
        if host == 'gitlab' and (line.startswith('[') or line.startswith('^[')):
            match = re.fullmatch(r'(\^)?\[([^\[\]]+)\](?:\[([1-9][0-9]*)\])?(?:[ \t]+(.*))?', line)
            if not match or not match.group(2).strip():
                add(n, 'unparsable-section', 'error', "unparsable section heading '%s'; ignoring heading so following entries join previous section" % line)
                continue
            name = match.group(2).strip()
            active = next ( (s for s in sections if s.name and s.name.casefold() == name.casefold()), None)
            if active is None:
                active = Section(name, not bool(match.group(1)))
                sections.append(active)
            elif not match.group(1):
                active.required = True
            words = strip_comment(re.split(r'[ \t]+', match.group(4)) if match.group(4) else [], n)
            active.defaults, _ = owners(words, n)
            continue
        pat, rest = pattern_parts(line)
        words = strip_comment(re.split(r'[ \t]+', rest) if rest else [], n)
        exclusion = host == 'gitlab' and pat.startswith('!')
        checked = pat[1:] if exclusion else pat
        problem = pattern_error(checked, host)
        if exclusion and words and not problem:
            problem = ('invalid-pattern', 'error', "exclusion '%s' cannot have owners" % pat)
        if problem:
            add(n, *problem)
            continue
        usable, bad = owners(words, n)
        if host == 'github' and bad:
            continue
        if host == 'gitlab' and not exclusion:
            if not words:
                usable = list(active.defaults)
            if not usable:
                add(n, 'zero-usable-owners', 'warn', "entry '%s' has zero usable owners (auto-approved on GitLab)" % pat)
        active.rules.append((compile_pattern(checked, host), usable, n, exclusion))
    return display, findings, sections


def resolve(sections: list[Section], path: str) -> Resolution:
    required: list[str] = []
    optional: list[str] = []
    req_lines: list[str] = []
    opt_lines: list[str] = []
    for section in sections:
        found: tuple[list[str], int] | None = None
        for regex, owners, n, exclusion in section.rules:
            if regex.fullmatch(path):
                if exclusion:
                    found = None
                    break
                found = (owners, n)
        if found is not None:
            dest, nums = (required, req_lines) if section.required else (optional, opt_lines)
            for owner in found[0]:
                if owner.lower() not in [x.lower() for x in dest]:
                    dest.append(owner)
            if section.required or found[0]:
                nums.append(str(found[1]))
    return required, req_lines, optional, opt_lines


def show_findings(display: str, findings: list[Finding], allowed: set[str] | None = None) -> None:
    for n, check, level, message in sorted(findings, key=lambda f: f[0]):
        if allowed is None or check in allowed:
            print('%s:%s %s %s: %s' % (display, n, check, level, message))


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command', required=True)
    lint = sub.add_parser('lint')
    lint.add_argument('file')
    lint.add_argument('--location')
    lint.add_argument('--also-present', action='append', default=[])
    own = sub.add_parser('owners')
    own.add_argument('file')
    own.add_argument('--paths', required=True)
    diff = sub.add_parser('diff')
    diff.add_argument('old')
    diff.add_argument('new')
    diff.add_argument('--paths', required=True)
    diff.add_argument('--location')
    for p in (lint, own, diff):
        p.add_argument('--host', choices=('github', 'gitlab'), required=True)
        p.add_argument('--roster')
    args = parser.parse_args()
    locations = ['.github', 'root', 'docs'] if args.host == 'github' else ['root', 'docs', '.gitlab']
    location = getattr(args, 'location', None)
    if location is not None and location not in locations:
        parser.error('invalid location for host')
    present = []
    if args.command == 'lint':
        present = [part for item in args.also_present for part in item.split(',')]
        if present and (location is None or any(x not in locations for x in present)):
            parser.error('invalid --also-present or missing --location')
    try:
        roster = roster_file(args.roster)
        paths = paths_file(args.paths) if args.command != 'lint' else []
        if args.command == 'diff':
            old = parse(args.old, args.host, roster, 'diff')
            new = parse(args.new, args.host, roster, 'diff')
            for item in (old, new):
                show_findings(item[0], item[1], {'file-too-large'})
            failure = any(f[1] == 'file-too-large' for item in (old, new) for f in item[1])
            for path in paths:
                before = resolve(old[2], path)[0]
                after = resolve(new[2], path)[0]
                oldmap = {x.lower(): x for x in before}
                newmap = {x.lower(): x for x in after}
                if before and not after:
                    print('%s:0 owner-loss error: path %s lost all required owners (was %s; now none)' % (new[0], path, ','.join(before)))
                    failure = True
                added = [newmap[x] for x in sorted(newmap.keys() - oldmap.keys())]
                removed = [oldmap[x] for x in sorted(oldmap.keys() - newmap.keys())]
                if added or removed:
                    print('%s:0 owner-change info: path %s added=%s removed=%s' % (new[0], path, ','.join(added) or 'none', ','.join(removed) or 'none'))
            location = location or locations[0]
            self_path = {'root': 'CODEOWNERS', 'docs': 'docs/CODEOWNERS', '.github': '.github/CODEOWNERS', '.gitlab': '.gitlab/CODEOWNERS'}[location]
            before, after = resolve(old[2], self_path)[0], resolve(new[2], self_path)[0]
            if not after:
                if before:
                    print('%s:0 self-owner-dropped warn: %s lost its required owner (was %s; now none)' % (new[0], self_path, ','.join(before)))
                else:
                    print('%s:0 self-owner-missing warn: %s has no required owner in NEW (never owned)' % (new[0], self_path))
            return int(failure)
        display, findings, sections = parse(args.file, args.host, roster, args.command)
        if args.command == 'lint':
            higher = [x for x in locations if x in present and locations.index(x) < locations.index(location)] if location else []
            if higher:
                findings.insert(0, (0, 'shadowed-file', 'warn', 'location %s is shadowed by higher-priority location(s): %s' % (location, ', '.join(higher))))
            show_findings(display, findings)
            return int(any(f[2] == 'error' for f in findings))
        show_findings(display, findings, {'file-too-large', 'unknown-owner', 'zero-usable-owners'})
        for path in paths:
            owners, nums, optional, optnums = resolve(sections, path)
            output = '%s owners=%s rule=%s' % (path, ','.join(owners) or 'none', ','.join(nums) or 'none')
            if optional:
                output += ' optional=%s optional_rule=%s' % (','.join(optional), ','.join(optnums))
            print(output)
        return int(any(f[1] == 'file-too-large' for f in findings))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
