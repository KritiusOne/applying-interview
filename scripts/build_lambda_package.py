#!/usr/bin/env python3
"""Build a Linux-compatible AWS Lambda zip without using the local .venv."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = REPO_ROOT / "build" / "lambda.zip"
DEFAULT_REQUIREMENTS = REPO_ROOT / "requirements.lambda.lock"
APP_SOURCE = REPO_ROOT / "app"

PLATFORM_TAGS = {
    "x86_64": (
        "manylinux_2_28_x86_64",
        "manylinux2014_x86_64",
    ),
    "arm64": (
        "manylinux_2_28_aarch64",
        "manylinux2014_aarch64",
    ),
}

FORBIDDEN_SUFFIXES = (".pyc", ".pyo", ".tfstate", ".tfplan", ".pem", ".key")
FORBIDDEN_NAMES = {".env", ".git", ".venv", "terraform.tfstate"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Build a reproducible Linux Lambda zip from the pinned runtime "
            "lockfile and the app/ package."
        )
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Zip output path (default: <repo>/build/lambda.zip).",
    )
    parser.add_argument(
        "--requirements",
        type=Path,
        default=DEFAULT_REQUIREMENTS,
        help="Pinned requirements file (default: requirements.lambda.lock).",
    )
    parser.add_argument(
        "--architecture",
        choices=sorted(PLATFORM_TAGS),
        default="x86_64",
        help="Target Lambda architecture (default: x86_64).",
    )
    parser.add_argument(
        "--python-version",
        default="3.15",
        help="Target Python version for wheels (default: 3.15).",
    )
    parser.add_argument(
        "--abi",
        default="cp315",
        help="Target Python ABI for wheels (default: cp315).",
    )
    parser.add_argument(
        "--staging-dir",
        type=Path,
        default=None,
        help="Optional work directory; it is deleted and recreated by the build.",
    )
    return parser.parse_args()


def _copy_application_sources(staging: Path) -> None:
    for source in sorted(APP_SOURCE.rglob("*.py")):
        relative = source.relative_to(REPO_ROOT)
        if any(
            part in {"__pycache__", ".venv", "tests", "ai", ".git"}
            for part in relative.parts
        ):
            continue
        destination = staging / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)


def _install_dependencies(
    staging: Path,
    *,
    requirements: Path,
    architecture: str,
    python_version: str,
    abi: str,
) -> None:
    command = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--quiet",
        "--disable-pip-version-check",
        "--no-compile",
        "--no-deps",
        "--target",
        str(staging),
        "--requirement",
        str(requirements),
        "--python-version",
        python_version,
        "--implementation",
        "cp",
        "--abi",
        abi,
        "--only-binary=:all:",
    ]
    for platform_tag in PLATFORM_TAGS[architecture]:
        command.extend(["--platform", platform_tag])
    subprocess.run(command, check=True)

    bin_dir = staging / "bin"
    if bin_dir.exists():
        shutil.rmtree(bin_dir)
    for cache_dir in list(staging.rglob("__pycache__")):
        shutil.rmtree(cache_dir)
    for compiled in list(staging.rglob("*.pyc")):
        compiled.unlink()


def _validate_staging(staging: Path) -> None:
    forbidden: list[str] = []
    for path in staging.rglob("*"):
        relative = path.relative_to(staging).as_posix()
        if path.name in FORBIDDEN_NAMES or path.name.startswith(".env."):
            forbidden.append(relative)
        elif path.suffix in FORBIDDEN_SUFFIXES:
            forbidden.append(relative)
        elif relative.startswith(("tests/", "ai/", ".git/", ".venv/")):
            forbidden.append(relative)
    if forbidden:
        raise RuntimeError(
            "Refusing to package forbidden files: " + ", ".join(sorted(forbidden))
        )
    if not (staging / "app" / "main.py").is_file():
        raise RuntimeError("Packaged app/main.py is missing.")
    if not (staging / "app" / "infrastructure" / "jobs" / "release_expired_reservations.py").is_file():
        raise RuntimeError("Packaged expiration job handler is missing.")


def _zip_staging(staging: Path, output: Path) -> int:
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()
    entries = 0
    with zipfile.ZipFile(
        output,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
    ) as archive:
        for path in sorted(p for p in staging.rglob("*") if p.is_file()):
            relative = path.relative_to(staging).as_posix()
            info = zipfile.ZipInfo(relative, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            mode = 0o755 if path.suffix == ".so" else 0o644
            info.external_attr = (0o100000 | mode) << 16
            archive.writestr(info, path.read_bytes(), compresslevel=9)
            entries += 1
    with zipfile.ZipFile(output) as archive:
        bad = archive.testzip()
        if bad is not None:
            raise RuntimeError(f"Corrupt zip entry: {bad}")
    return entries


def main() -> int:
    args = parse_args()
    requirements = args.requirements.resolve()
    output = args.output.resolve()
    if not requirements.is_file():
        raise FileNotFoundError(f"Requirements lockfile not found: {requirements}")
    if output == REPO_ROOT or REPO_ROOT not in output.parents:
        raise ValueError("Output must stay inside the repository build directory.")
    if output.suffix != ".zip":
        raise ValueError("Output path must end in .zip.")

    staging = (
        args.staging_dir.resolve()
        if args.staging_dir is not None
        else output.parent / "lambda-staging"
    )
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    try:
        _copy_application_sources(staging)
        _install_dependencies(
            staging,
            requirements=requirements,
            architecture=args.architecture,
            python_version=args.python_version,
            abi=args.abi,
        )
        _validate_staging(staging)
        entries = _zip_staging(staging, output)
    finally:
        if staging.exists():
            shutil.rmtree(staging)

    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    size_bytes = output.stat().st_size
    print(f"artifact={output}")
    print(f"architecture={args.architecture}")
    print(f"python_version={args.python_version}")
    print(f"requirements={requirements.name}")
    print(f"entries={entries}")
    print(f"size_bytes={size_bytes}")
    print(f"sha256={digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
