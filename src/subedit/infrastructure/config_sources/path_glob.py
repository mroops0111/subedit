import functools
import pathlib
import re


# The characters a regular expression's class reads otherwise than a glob's class, which means each literally.
_CLASS_SPECIALS = frozenset('\\[]&~|^')

# The named classes git reads inside a class, such as [[:digit:]], by the characters each stands for.
_NAMED_CLASSES = {
    'alnum': 'a-zA-Z0-9',
    'alpha': 'a-zA-Z',
    'digit': '0-9',
    'lower': 'a-z',
    'upper': 'A-Z',
    'space': ' \\t\\n\\r\\f\\v',
    'xdigit': '0-9a-fA-F',
}


def matches(target: pathlib.Path, root: pathlib.Path, patterns: tuple[str, ...]) -> bool:
    """Whether a pattern names the path, relative to the project's root, or a folder it sits in, as git reads one.

    As in a .gitignore file, * and ? stay inside one folder while ** spans any number of them.
    A pattern without a slash names a file or folder at any depth, and one that opens with a slash only at the root.
    A pattern that ends in a slash names a folder only.
    """
    try:
        relative = target.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        relative = target.resolve().as_posix()
    parts = relative.split('/')
    folders = ['/'.join(parts[:depth]) for depth in range(1, len(parts))]
    for pattern in patterns:
        candidates = folders if pattern.endswith('/') else [relative, *folders]
        if any(compile_pattern(pattern).fullmatch(candidate) for candidate in candidates):
            return True
    return False


@functools.cache
def compile_pattern(pattern: str) -> re.Pattern[str]:
    """The expression a pattern stands for, which raises a ValueError naming the pattern when it cannot be read."""
    body = pattern.rstrip('/')
    anchored = '/' in body
    body = body.removeprefix('/')
    parts: list[str] = [] if anchored else ['(?:.*/)?']
    index = 0
    while index < len(body):
        if body.startswith('**/', index):
            parts.append('(?:.*/)?')
            index += 3
        elif body.startswith('**', index):
            parts.append('.*')
            index += 2
        elif body[index] == '*':
            parts.append('[^/]*')
            index += 1
        elif body[index] == '?':
            parts.append('[^/]')
            index += 1
        elif body[index] == '\\' and index + 1 < len(body):
            parts.append(re.escape(body[index + 1]))
            index += 2
        elif body[index] == '[' and (close := _class_end(body, index)) != -1:
            parts.append(_character_class(pattern, body[index + 1 : close]))
            index = close + 1
        else:
            parts.append(re.escape(body[index]))
            index += 1
    try:
        return re.compile(''.join(parts))
    except re.error as error:
        raise ValueError(f'{pattern!r} is no glob subedit can read, since {error}') from None


# A class opens with ! or ^ to negate it, and a ] first among its members is one of them rather than its end.
def _class_end(body: str, start: int) -> int:
    index = start + 1
    if index < len(body) and body[index] in '!^':
        index += 1
    if index < len(body) and body[index] == ']':
        index += 1
    while index < len(body) and body[index] != ']':
        named_end = body.find(':]', index + 2) if body.startswith('[:', index) else -1
        index = named_end + 2 if named_end != -1 else index + (2 if body[index] == '\\' else 1)
    return index if index < len(body) else -1


# A class never matches the slash between folders, as in git, even through a range that spans one.
def _character_class(pattern: str, members: str) -> str:
    negated = members[:1] in ('!', '^')
    members = members[1:] if negated else members
    escaped: list[str] = []
    index = 0
    while index < len(members):
        character = members[index]
        named_end = members.find(':]', index + 2) if members.startswith('[:', index) else -1
        if named_end != -1:
            name = members[index + 2 : named_end]
            if name not in _NAMED_CLASSES:
                raise ValueError(f'{pattern!r} is no glob subedit can read, since it names no class called {name}')
            escaped.append(_NAMED_CLASSES[name])
            index = named_end + 2
            continue
        if character == '\\' and index + 1 < len(members):
            index += 1
            character = members[index]
        escaped.append(f'\\{character}' if character in _CLASS_SPECIALS else character)
        index += 1
    body = ''.join(escaped)
    return f'[^/{body}]' if negated else f'(?!/)[{body}]'
