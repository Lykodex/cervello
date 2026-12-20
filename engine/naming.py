"""The single product-name constant and every name derived from it.

Layer 0. This is the only module in the code base where the product name may
appear. Everything else imports the derived
names from here. Skill names are deliberately *not* derived from this constant:
they stay the same whatever the final product name is.
"""

from __future__ import annotations

# The working name. Changing this one string renames the hidden system folder,
# the entry file, the machine folder and the environment-variable prefix.
PRODUCT = "cervello"

# Hidden system folder at the vault root (managed + local areas live inside).
SYSTEM_DIR = "." + PRODUCT

# Two-stage entry file at the vault root (written by setup).
ENTRY_FILE = PRODUCT + ".py"

# Folder name of the machine area root (see paths.machine_root).
MACHINE_DIR = PRODUCT

# Prefix of every environment variable the system reads.
ENV_PREFIX = PRODUCT.upper() + "_"

# Overrides the machine area root (tests and custom installs).
ENV_HOME = ENV_PREFIX + "HOME"

# Marker word of the managed instruction block: the block in the
# client's instruction file sits between two HTML comments that carry it.
BLOCK_TAG = PRODUCT

# Skill names (owner decision): NOT derived
# from PRODUCT. They stay the same whatever the final product name is.
SKILL_MEMORY = "cervello"
SKILL_DOCTOR = "cervello-dottore"
SKILL_UPGRADE = "cervello-aggiorna"
SKILL_REVIEW = "cervello-controllo"
SKILL_IMPORT = "importa-dati"
SKILL_DREAM = "cervello-sogno"
# The skills on the critical path; the others do
# not hold up the first release.
CRITICAL_SKILLS = (SKILL_MEMORY, SKILL_DOCTOR, SKILL_UPGRADE)

# The public repository ("owner/name" on the hosting service). Every network
# address the system uses is derived from this one constant: the release
# page, the packages and the release list. None means no address at all
# (the version query then answers "unknown").
REPOSITORY: str | None = "Lykodex/" + PRODUCT
REPOSITORY_HOST = "https://github.com"
# Raw files of the repository's release branch: the release list is the
# file on that branch, so a withdrawal is seen as soon as the branch has it.
RAW_FILE_HOST = "https://raw.githubusercontent.com"
RELEASE_BRANCH = "main"
# The install instructions for an agent, at the repository root (generated
# from the install message asset). Its address is a raw file: fetch tools
# get plain Markdown, not a web page around it.
INSTALL_INSTRUCTIONS = "INSTALLA.md"
# The backup guide (git and a private GitHub repository), for the memory
# skill: an agent asked for a backup reads it at this path of the branch.
BACKUP_GUIDE = "guide/backup-github.md"


def repository_url() -> str | None:
    """``https://github.com/<owner>/<name>``, or None without a repository."""
    return REPOSITORY_HOST + "/" + REPOSITORY if REPOSITORY else None


def release_page_url() -> str | None:
    """The repository's release page (packages and their checksum files)."""
    base = repository_url()
    return base + "/releases" if base else None


def raw_file_url(name: str) -> str | None:
    """A file at the root of the release branch, as raw bytes."""
    if not REPOSITORY:
        return None
    return RAW_FILE_HOST + "/" + REPOSITORY + "/" + RELEASE_BRANCH + "/" + name


def install_instructions_url() -> str | None:
    """Where an agent reads how to install or upgrade (raw Markdown)."""
    return raw_file_url(INSTALL_INSTRUCTIONS)


def backup_guide_url() -> str | None:
    """The backup guide as raw Markdown, or None without a repository."""
    return raw_file_url(BACKUP_GUIDE)


def env_var(suffix: str) -> str:
    """Return the full name of an environment variable, e.g. ``HOME`` -> ``<PREFIX>HOME``."""
    if not suffix or not suffix.replace("_", "").isalnum() or not suffix.isupper():
        raise ValueError("environment variable suffix must be upper-case alphanumeric")
    return ENV_PREFIX + suffix
