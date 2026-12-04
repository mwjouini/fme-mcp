"""PathGuard: File system sandboxing and directory traversal protection."""

from __future__ import annotations

import os
from pathlib import Path

from fme_mcp.core.config import settings
from fme_mcp.core.errors import PathTraversalError

_WINDOWS_RESERVED_DEVICES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


class PathGuard:
    """Enforces strict path containment within allowed directories."""

    def __init__(self, allowed_dirs: list[str] | None = None) -> None:
        raw_dirs = allowed_dirs if allowed_dirs is not None else settings.allowed_dirs
        self.allowed_dirs = [Path(d).resolve() for d in raw_dirs if d]

    @staticmethod
    def _validate_raw_segments(target_path: str) -> None:
        """Reject Windows device names, trailing dots/spaces, ADS colons, and device namespaces."""
        if target_path.startswith(("\\\\?\\", "\\\\.\\", "//?/", "//./")):
            raise PathTraversalError("Device and extended-length path namespaces are not permitted")

        normalized = target_path.replace("\\", "/")
        segments = normalized.split("/")
        for idx, seg in enumerate(segments):
            if not seg or seg in (".", ".."):
                continue

            # Allow Windows drive prefix (e.g. "C:") only at segment 0; reject NTFS ADS colons
            if idx == 0 and len(seg) >= 2 and seg[0].isalpha() and seg[1] == ":":
                remainder = seg[2:]
                if ":" in remainder:
                    raise PathTraversalError("Path contains illegal alternate data stream colon")
                if not remainder:
                    continue
                check_seg = remainder
            else:
                if ":" in seg:
                    raise PathTraversalError("Path contains illegal alternate data stream colon")
                check_seg = seg

            if check_seg != check_seg.rstrip(" ."):
                raise PathTraversalError("Path component contains trailing spaces or dots")

            stem = check_seg.rstrip(" .").split(".", 1)[0].upper()
            if stem in _WINDOWS_RESERVED_DEVICES:
                raise PathTraversalError("Path contains reserved Windows device name")

    @staticmethod
    def _is_within_base(candidate: Path, base: Path) -> bool:
        try:
            candidate.relative_to(base)
            return True
        except ValueError:
            return False

    def validate_path(self, target_path: str, must_exist: bool = False) -> Path:
        """Validate and canonicalise target path against allowlist.

        Args:
            target_path: Path string to validate.
            must_exist: Whether the path must already exist.

        Returns:
            Resolved canonical Path object.

        Raises:
            PathTraversalError: If path escapes allowed directories or contains illegal sequences.
        """
        if not target_path or "\0" in target_path:
            raise PathTraversalError("Path contains null byte or is empty")

        self._validate_raw_segments(target_path)

        if not self.allowed_dirs:
            raise PathTraversalError("Access denied: no allowed directories are configured.")

        raw_abs = Path(os.path.abspath(target_path))

        # Resolve path to canonical absolute representation
        try:
            resolved = Path(target_path).resolve(strict=must_exist)
        except FileNotFoundError as e:
            raise PathTraversalError("Target path does not exist") from e
        except Exception as e:
            raise PathTraversalError("Failed to resolve target path") from e

        if must_exist and not resolved.exists():
            raise PathTraversalError("Target path does not exist")

        # Reject dangling symlinks (resolve() leaves is_symlink() True when target is missing)
        if resolved.is_symlink():
            raise PathTraversalError("Access denied: dangling symlinks are not permitted.")

        # Check containment within at least one allowed directory
        matched_base: Path | None = None
        for base in self.allowed_dirs:
            if self._is_within_base(resolved, base):
                matched_base = base
                break

        if matched_base is None:
            raise PathTraversalError("Access denied: target path is outside allowed directories.")

        # Verify no existing intermediate symlink/junction inside the allowed tree escapes containment
        is_junction_fn = getattr(os.path, "isjunction", None)
        for ancestor in (raw_abs, *raw_abs.parents):
            if not ancestor.exists() and not ancestor.is_symlink():
                continue
            if ancestor.is_symlink() or (is_junction_fn is not None and is_junction_fn(ancestor)):
                try:
                    target_resolved = ancestor.resolve(strict=True)
                except OSError as e:
                    raise PathTraversalError("Access denied: invalid symlink or junction.") from e
                if not any(self._is_within_base(target_resolved, b) for b in self.allowed_dirs):
                    raise PathTraversalError(
                        "Access denied: symlink or junction escapes allowed directories."
                    )

        return resolved


# Global PathGuard singleton
path_guard = PathGuard()
