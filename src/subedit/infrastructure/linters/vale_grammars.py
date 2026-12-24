import configparser
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time


# A fetch takes seconds, and a network that never answers must not hold up a commit for long.
_FETCH_TIMEOUT_SECONDS = 60
# How long a failed fetch holds off the next, so each command does not wait on the same failure.
_RETRY_AFTER_SECONDS = 3600

# Where `vale sync` puts each grammar, under the config's styles.
_GRAMMARS_FOLDER = pathlib.Path('config') / 'grammars'
# Both sit beside the config, on the same disk as the styles, so a fetched grammar moves into place in one step.
_STAGING_PREFIX = '.grammars-staging-'
_FAILED_MARKER = '.grammars-failed'


class ValeGrammars:
    """The grammars a Vale config names, which `vale sync` fetches and Vale reads each language through."""

    def __init__(self, config: pathlib.Path) -> None:
        self._config = config
        self._failed_marker = config.parent / _FAILED_MARKER

    def are_missing(self) -> bool:
        settings = _global_settings(self._config)
        names = [name.strip() for name in settings.get('Grammars', '').split(',') if name.strip()]
        folder = _styles_folder(self._config) / _GRAMMARS_FOLDER
        return any(not (folder / f'{name}.wasm').is_file() for name in names)

    def fetch(self, executable: str) -> None:
        """Fetch the grammars, unless a fetch failed within the last hour.

        They land in a folder of their own first, so a fetch cut short never leaves a damaged grammar behind.
        An install subedit cannot write to is left without them.
        """
        try:
            if self._failed_lately():
                return
            # Vale may still be writing for a moment after a fetch times out, which must not hide that it failed.
            with tempfile.TemporaryDirectory(
                dir=self._config.parent, prefix=_STAGING_PREFIX, ignore_cleanup_errors=True
            ) as staging:
                self._fetch_through(pathlib.Path(staging) / self._config.name, executable)
            if self.are_missing():
                self._failed_marker.touch()
        except OSError:
            return

    def _fetch_through(self, staged_config: pathlib.Path, executable: str) -> None:
        shutil.copyfile(self._config, staged_config)
        staged_styles = _styles_folder(staged_config)
        staged_styles.mkdir(parents=True, exist_ok=True)
        if not _sync(executable, staged_config):
            return
        folder = _styles_folder(self._config) / _GRAMMARS_FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        for grammar in (staged_styles / _GRAMMARS_FOLDER).glob('*.wasm'):
            grammar.replace(folder / grammar.name)

    def _failed_lately(self) -> bool:
        try:
            return time.time() - self._failed_marker.stat().st_mtime < _RETRY_AFTER_SECONDS
        except FileNotFoundError:
            return False


# Vale's global settings come before any section, which configparser needs a header for.
def _global_settings(config: pathlib.Path) -> configparser.SectionProxy:
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string('[global]\n' + config.read_text(encoding='utf-8'))
    return parser['global']


def _styles_folder(config: pathlib.Path) -> pathlib.Path:
    return config.parent / _global_settings(config).get('StylesPath', '')


# Vale draws its progress on stdout, which a draft needs, so it goes to stderr and a waiting command shows why.
def _sync(executable: str, config: pathlib.Path) -> bool:
    try:
        process = subprocess.run(  # noqa: S603
            [executable, f'--config={config}', 'sync'],
            stdout=_stderr_or_nothing(),
            check=False,
            timeout=_FETCH_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return False
    return process.returncode == 0


# A captured stderr, as under a test, has no descriptor for a child process to write to.
def _stderr_or_nothing() -> int:
    try:
        return sys.stderr.fileno()
    except (OSError, ValueError, AttributeError):
        return subprocess.DEVNULL
