"""Console entry point so ``poetry run tealc`` just works.

Wraps Sopel's own CLI (:func:`sopel.cli.run.main`) and defaults the config to
``tealc.cfg`` next to this project, so you do not have to remember ``-c`` or
``--config-dir``. Anything you pass through is still handled by Sopel, e.g.::

    poetry run tealc                  # start with ./tealc.cfg
    poetry run tealc -c other.cfg     # start with another config
    poetry run tealc stop             # stop the running instance
    poetry run tealc --version
"""

from __future__ import annotations

import os
import sys

from sopel.cli import run as sopel_run

#: Config name used when none is given.
DEFAULT_CONFIG = 'tealc.cfg'


def project_config_dir():
    """Directory holding the shipped ``tealc.cfg``.

    :return: an absolute path, or ``None`` if it cannot be found
    """
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.dirname(here),  # repo checkout / installed package parent
        os.getcwd(),
    ]
    for candidate in candidates:
        path = os.path.join(candidate, DEFAULT_CONFIG)
        if os.path.isfile(path):
            return candidate
    return None


def main(argv=None):
    """Run the bot, defaulting to the project's ``tealc.cfg``.

    :param argv: command line arguments (defaults to ``sys.argv[1:]``)
    :return: exit code
    """
    argv = list(argv if argv is not None else sys.argv[1:])

    # a subcommand was given: hand it straight to Sopel
    if argv and not argv[0].startswith('-'):
        return sopel_run.main(argv)

    # -h/--help/-V/--version are handled by Sopel's top-level parser and don't
    # accept the config options we're about to add
    if argv and argv[0] in ('-h', '--help', '-V', '--version'):
        return sopel_run.main(argv)

    config_dir = project_config_dir()
    if config_dir is None:
        # no shipped config found; let Sopel use its own defaults
        return sopel_run.main(argv)

    if not any(a in ('-c', '--config', '--config-dir') for a in argv):
        argv = ['--config-dir', config_dir, '-c', DEFAULT_CONFIG] + argv

    return sopel_run.main(argv)


if __name__ == '__main__':
    sys.exit(main())