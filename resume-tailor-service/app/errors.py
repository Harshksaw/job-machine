class TailorValidationError(Exception):
    """Raised when the model's manifest fails validation against the resume bank."""


class ClaudeCliError(Exception):
    """Raised when the `claude` CLI invocation fails (not found, timeout, non-zero exit, bad output)."""


class PdfCompileError(Exception):
    """Raised when pdflatex fails to produce a PDF."""


class CannotFitOnePageError(Exception):
    """Raised when the resume still exceeds one page after exhausting all trims."""


class JobGenerationError(Exception):
    """Raised when a generated application kit or answer fails validation."""


class JobStoreError(Exception):
    """Raised when the dossier store cannot be read without risking data loss."""


class JobDecisionConflictError(Exception):
    """Raised when an inbox decision is invalid for the dossier's current status."""


class PeopleStoreError(Exception):
    """Raised when mutating the people store could risk overwriting local data."""
