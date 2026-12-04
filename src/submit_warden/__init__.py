"""Submit Warden: a personal agent that guards deadline-bound submissions.

The decision engine is deterministic Python. The Deep Agent reads, narrates
and prepares the action. The approval is bound to the evidence hash of the
snapshot the user saw, so a late approval cannot run against newer evidence.
"""

__version__ = "0.1.0"
