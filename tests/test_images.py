import pytest

from iac_validator.images import ImageReference, parse_image_reference


@pytest.mark.parametrize(
    "reference, expected",
    [
        ("python", ImageReference(name="python")),
        ("python:3.13-slim", ImageReference(name="python", tag="3.13-slim")),
        (
            "test-registry:5000/test-app",
            ImageReference(name="test-registry:5000/test-app"),
        ),
        (
            "test-registry:5000/test-app:1.0.0@sha256:abc",
            ImageReference(
                name="test-registry:5000/test-app", tag="1.0.0", digest="sha256:abc"
            ),
        ),
        ("test-app@sha256:abc", ImageReference(name="test-app", digest="sha256:abc")),
    ],
)
def test_parse_image_reference(reference, expected):
    assert parse_image_reference(reference) == expected


@pytest.mark.parametrize(
    "reference, pinned",
    [
        ("python", False),
        ("python:latest", False),
        ("python:3.13", True),
        ("python@sha256:abc", True),
        ("scratch", True),
    ],
)
def test_image_reference_is_pinned(reference, pinned):
    assert parse_image_reference(reference).is_pinned is pinned


@pytest.mark.parametrize(
    "reference, unresolved",
    [
        ("python:${PYTHON_VERSION}", True),
        ("$REGISTRY/test-app:1.0.0", True),
        ("{{ .Values.image }}", True),
        ("python:3.13", False),
    ],
)
def test_image_reference_is_unresolved(reference, unresolved):
    assert parse_image_reference(reference).is_unresolved is unresolved
