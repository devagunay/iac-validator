"""Container image references."""

from dataclasses import dataclass

# Docker resolves an image reference without a tag to this tag
DEFAULT_TAG = "latest"
# Special base image of an empty file system that has no tag
SCRATCH_IMAGE = "scratch"


@dataclass(frozen=True)
class ImageReference:
    """Container image reference split into name, tag and digest."""

    name: str
    tag: str = ""
    digest: str = ""

    @property
    def is_pinned(self) -> bool:
        """Tell whether the reference points to a fixed image version: a digest,
        or a tag other than latest."""
        if self.digest or self.name == SCRATCH_IMAGE:
            return True
        return bool(self.tag) and self.tag != DEFAULT_TAG

    @property
    def is_unresolved(self) -> bool:
        """Tell whether the reference still contains a variable."""
        return "$" in self.name or "$" in self.tag or "{{" in self.name


def parse_image_reference(reference: str) -> ImageReference:
    """Split an image reference such as registry:5000/app:1.0@sha256:... into
    its name, tag and digest."""
    name, _, digest = reference.strip().partition("@")
    last_segment_start = name.rfind("/") + 1
    tag_separator = name.rfind(":")
    if tag_separator >= last_segment_start:
        return ImageReference(
            name=name[:tag_separator], tag=name[tag_separator + 1 :], digest=digest
        )
    return ImageReference(name=name, digest=digest)
