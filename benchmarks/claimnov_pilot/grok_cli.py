"""Local grok argv for a ClaimNov later-realized rerun.

Importing this module does not start a process and does not read an API key.
"""

from autopaperreview.proposal.priority import grok_command

LR50_MODEL = "grok-4.7-build"
ABSTRACT_CHARS = 280


def lr50_grok_argv() -> list[str]:
    """The local grok CLI argv with the later-realized model filled in.

    A ``review.toml`` command list keeps ``{model}`` and sets ``model`` to
    ``LR50_MODEL``. ``{system_file}`` stays for the command transport.
    """
    return [LR50_MODEL if part == "{model}" else part for part in grok_command()]
