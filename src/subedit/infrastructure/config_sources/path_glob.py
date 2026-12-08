import functools
import pathlib
import re


# The characters a regular expression's class reads as set operations, which a glob's class means literally.
_CLASS_OPERATORS = re.compile(r'([\\\[&~|])')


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
        elif body[index] == '[' and (close := body.find(']', index + 2)) != -1:
            parts.append(_character_class(pattern, body[index + 1 : close]))
            index = close + 1
        else:
            parts.append(re.escape(body[index]))
            index += 1
    try:
        return re.compile(''.join(parts))
    except re.error as error:
        raise ValueError(f'{pattern!r} is no glob subedit can read, since {error}') from None


# A class never matches the slash between folders, as in git.
def _character_class(pattern: str, members: str) -> str:
    negated = members.startswith('!')
    members = members.removeprefix('!').replace('/', '')
    if not members:
        raise ValueError(f'{pattern!r} is no glob subedit can read, since a class names no character but a slash')
    escaped = _CLASS_OPERATORS.sub(r'\\\1', members)
    return f'[^/{escaped}]' if negated else f'[{escaped}]'
