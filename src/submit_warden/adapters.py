"""One seam, kept on purpose.

Submit Warden was built for contest notices. The same decision engine reads
a bill or a grant correction through a different adapter, and nothing else
changes. This interface is the whole of that claim; no second product is
shipped here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from .models import Notice


class NoticeAdapter(Protocol):
    def load(self, path: str | Path) -> Notice: ...
