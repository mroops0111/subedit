import re


# Front matter opens a document, in YAML between --- fences or in TOML between +++ fences.
_FRONT_MATTER = re.compile(
    r'\A(?P<fence>---|\+\+\+)[ \t]*\r?\n(?P<body>.*?)^(?P=fence)[ \t]*\r?$', re.DOTALL | re.MULTILINE
)
# A title set at the top level, where a value that opens with a number sign is a comment.
_TITLE = re.compile(r'^title[ \t]*[:=][ \t]*(?P<value>[^\s#].*)$', re.MULTILINE)
# The keys below a TOML table's header belong to the table.
_TOML_TABLE = re.compile(r'^\[', re.MULTILINE)


def front_matter_title(text: str) -> str:
    """The title a document's front matter sets, which a site renders as the page's heading, or nothing."""
    front_matter = _FRONT_MATTER.match(text)
    if front_matter is None:
        return ''
    body = front_matter['body']
    if front_matter['fence'] == '+++':
        body = _TOML_TABLE.split(body, maxsplit=1)[0]
    title = _TITLE.search(body)
    return title['value'].strip().strip('\'"').strip() if title is not None else ''
