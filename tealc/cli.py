"""Console entry point so ``poetry run ASCIISERV`` just works.

Wraps Sopel's own CLI (:func:`sopel.cli.run.main`) and defaults the config to
``tealc.cfg`` in the current directory, so you do not have to remember ``-c`` or
``--config-dir``. Anything you pass through is still handled by Sopel, e.g.::

    poetry run ASCIISERV                  # start with ./tealc.cfg
    poetry run ASCIISERV -c other.cfg     # start with another config
    poetry run ASCIISERV stop             # stop the running instance
    poetry run ASCIISERV --version
"""

from __future__ import annotations

import os
import sys

from sopel.cli import run as sopel_run

#: Config name looked for in the current directory.
DEFAULT_CONFIG = 'tealc.cfg'

#: Options that already point us at a config, so we stay out of the way.
CONFIG_ARGS = ('-c', '--config', '--config-dir')


def project_config_dir():
    """Directory to load ``tealc.cfg`` from: the current working directory.

    :return: the absolute cwd if it holds a ``tealc.cfg``, else ``None``
    """
    cwd = os.getcwd()
    if os.path.isfile(os.path.join(cwd, DEFAULT_CONFIG)):
        return cwd
    return None


def main(argv=None):
    """Run the bot, defaulting to ``./tealc.cfg``.

    :param argv: command line arguments (defaults to ``sys.argv[1:]``)
    :return: exit code
    """
    argv = list(argv if argv is not None else sys.argv[1:])

    # -h/--help/-V/--version are handled by Sopel's top-level parser, which
    # knows nothing about config options
    if argv and argv[0] in ('-h', '--help', '-V', '--version'):
        return sopel_run.main(argv)

    # caller pointed us at their own config, or there is no ./tealc.cfg
    if any(arg in CONFIG_ARGS for arg in argv):
        return sopel_run.main(argv)

    config_dir = project_config_dir()
    if config_dir is None:
        return sopel_run.main(argv)

    # Appended, not prepended: Sopel's subcommands each accept -c/--config-dir,
    # so this works for `ASCIISERV`, `ASCIISERV start`, and `ASCIISERV stop` alike.
    argv = argv + ['--config-dir', config_dir, '-c', DEFAULT_CONFIG]
    return sopel_run.main(argv)


if __name__ == '__main__':
    sys.exit(main())