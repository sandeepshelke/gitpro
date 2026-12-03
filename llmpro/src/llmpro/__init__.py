"""llmpro: turn every AI assistant's chats, memories and instructions on a machine into one plain-text
store, keep secrets out of it, and keep it in step across machines."""

# llmpro ships in the gitpro package and has its version, written only in src/gitpro/VERSION.
from gitpro import __version__

# Raised whenever a change to the redactor (redact.py) can change what it writes. The store records the
# number it was written with, so a machine with an older tool can not rewrite what a newer one wrote.
REDACT_VERSION = 1
