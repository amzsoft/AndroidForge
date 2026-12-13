
#!/usr/bin/env python3
"""AndroidForge — Build Project.

Builds Android and Flutter projects.
For Android/Gradle projects, always prefers the project's Gradle Wrapper
and synchronizes its Gradle version with the detected Android Gradle Plugin.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


def run(
    cmd: list[str],
    cwd: Path,
    log_file: Path,
    env: dict[str, str] | None = None
) -> tuple[int, str]:

    log_file.parent.mkdir(parents=True, exist_ok=True)

    print(f"\n=== Running: {' '.join(cmd)}", flush=True)
    print(f"    cwd: {cwd}", flush=True)
    print(f"    log: {log_file}", flush=True)

    start = time.time()
    full_env = os.environ.copy()

    if env:
        full_env.update(env)

    with log_file.open("w", encoding="utf-8", errors="replace") as f:
        f.write(f"$ {' '.join(cmd)}\n")
        f.write(f"# cwd: {cwd}\n\n")
        f.flush()

        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            env=full_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

        assert proc.stdout is not None

        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            f.write(line)

        rc = proc.wait()

    elapsed = time.time() - start
    print(f"=== Exit {rc} after {elapsed:.1f}s", flush=True)

    return rc, str(log_file)


def detect_agp_version(root: Path) -> str | None:
    """Detect Android Gradle Plugin version from Gradle files."""

    patterns = [
        re.compile(
            r'id\s*\(?\s*["\']com\.android\.(?:application|library)["\']'
            r'[\s\S]{0,500}?version\s*(?:=\s*)?["\']([^"\']+)["\']'
        ),
        re.compile(
            r'com\.android\.tools\.build:gradle:([0-9][0-9A-Za-z.+-]*)'
        ),
    ]

    excluded = {
        ".gradle", "build", ".git", ".androidforge",
        "node_modules"
    }

    for path in root.rglob("*"):
        if not path.is_file():
            continue

        if path.name not in (
            "build.gradle",
            "build.gradle.kts",
            "settings.gradle",
            "settings.gradle.kts",
            "libs.versions.toml",
        ):
            continue

        if any(part in excluded for part in path.parts):
            continue

        try:
            content = path.read_text(
                encoding="utf-8",
                errors="ignore"
            )
        except OSError:
            continue

        for pattern in patterns:
            match = pattern.search(content)
            if match:
                version = match.group(1)
                if re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][\w.-]+)?", version):
                    return version

        # Basic support for version catalogs.
        if path.name == "libs.versions.toml":
            versions_section = re.search(
                r"(?ms)^\[versions\](.*?)(?=^\[|\Z)",
                content
            )

            plugins_section = re.search(
                r"(?ms)^\[plugins\](.*?)(?=^\[|\Z)",
                content
            )

            if versions_section and plugins_section:
                plugins = plugins_section.group(1)

                if "com.android.application" in plugins or \
                   "com.android.library" in plugins:

                    version_ref = re.search(
                        r'version\.ref\s*=\s*["\']([^"\']+)["\']',
                        plugins
                    )

                    if version_ref:
                        key = re.escape(version_ref.group(1))
                        version_match = re.search(
                            rf'(?m)^\s*{key}\s*=\s*["\']([^"\']+)["\']',
                            versions_section.group(1)
                        )

                        if version_match:
                            return version_match.group(1)

    return None


def required_gradle_version(
    agp_version: str | None,
    toolchain_version: str | None
) -> str | None:
    """Resolve the required Gradle version."""

    # Explicit compatibility requirement from the reported build error.
    if agp_version == "9.1.1":
        return "9.3.1"

    return toolchain_version or None


def update_wrapper(
    root: Path,
    gradle_version: str,
    log_dir: Path
) -> Path | None:
    """Create or update the Gradle Wrapper."""

    wrapper_dir = root / "gradle" / "wrapper"
    properties = wrapper_dir / "gradle-wrapper.properties"
    jar = wrapper_dir / "gradle-wrapper.jar"
    gradlew = root / "gradlew"

    wrapper_dir.mkdir(parents=True, exist_ok=True)

    distribution_url = (
        "https\\://services.gradle.org/distributions/"
        f"gradle-{gradle_version}-bin.zip"
    )

    if properties.exists():
        content = properties.read_text(
            encoding="utf-8",
            errors="replace"
        )

        if re.search(r"(?m)^distributionUrl=", content):
            content = re.sub(
                r"(?m)^distributionUrl=.*$",
                f"distributionUrl={distribution_url}",
                content
            )
        else:
            content += f"\ndistributionUrl={distribution_url}\n"

        properties.write_text(content, encoding="utf-8")

    else:
        properties.write_text(
            "distributionBase=GRADLE_USER_HOME\n"
            "distributionPath=wrapper/dists\n"
            "zipStoreBase=GRADLE_USER_HOME\n"
            "zipStorePath=wrapper/dists\n"
            f"distributionUrl={distribution_url}\n",
            encoding="utf-8"
        )

    print(
        f"Gradle Wrapper distribution set to {gradle_version}",
        flush=True
    )

    # If the wrapper JAR or launcher script is missing,
    # regenerate them using the installed system Gradle.
    if not jar.exists() or not gradlew.exists():

        print("Regenerating Gradle Wrapper...", flush=True)

        cmd = [
            "gradle",
            "wrapper",
            "--gradle-version",
            gradle_version,
            "--distribution-type",
            "bin"
        ]

        rc, _ = run(
            cmd,
            root,
            log_dir / "regenerate-wrapper.log"
        )

        if rc != 0:
            print("ERROR: Gradle Wrapper regeneration failed.", flush=True)
            return None

        # Ensure the requested version is retained.
        if properties.exists():
            content = properties.read_text(
                encoding="utf-8",
                errors="replace"
            )

            content = re.sub(
                r"(?m)^distributionUrl=.*$",
                f"distributionUrl={distribution_url}",
                content
            )

            properties.write_text(content, encoding="utf-8")

    if not gradlew.exists() or not jar.exists():
        print("ERROR: Gradle Wrapper files are incomplete.", flush=True)
        return None

    try:
        gradlew.chmod(gradlew.stat().st_mode | 0o111)
    except OSError:
        pass

    return gradlew


def normalize_gradle_command(
    cmd: list[str],
    gradlew: Path | None
) -> list[str]:
    """Replace system Gradle commands with the project Wrapper."""

    if not cmd or gradlew is None:
        return cmd

    executable = Path(cmd[0]).name.lower()

    if executable in ("gradle", "gradlew"):
        return ["/bin/sh", str(gradlew)] + cmd[1:]

    return cmd


def main() -> int:

    parser = argparse.ArgumentParser(
        description="AndroidForge build project"
    )

    parser.add_argument("--root", required=True)
    parser.add_argument("--detect", required=True)
    parser.add_argument("--toolchain", required=True)

    parser.add_argument(
        "--variant",
        default="auto",
        choices=["auto", "debug", "release", "bundle"]
    )

    parser.add_argument("--log-dir", default=None)
    parser.add_argument("--output", default=None)

    args = parser.parse_args()

    def load(value: str) -> Any:
        path = Path(value)

        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))

        return json.loads(value)

    detect = load(args.detect)
    toolchain = load(args.toolchain)

    root = Path(args.root).resolve()

    log_dir = (
        Path(args.log_dir)
        if args.log_dir
        else root.parent / "androidforge-logs"
    )

    log_dir.mkdir(parents=True, exist_ok=True)

    project_type = detect.get("project_type", "unknown")
    needs_flutter = toolchain.get("needs_flutter", False)

    all_commands = toolchain.get("build_commands", [])
    prep_commands = toolchain.get("prep_commands", []) or []

    # Filter build commands by requested variant.
    if args.variant != "auto":

        filtered = []

        for cmd in all_commands:
            cmd_str = " ".join(cmd).lower()

            if args.variant == "debug" and "debug" in cmd_str:
                filtered.append(cmd)

            elif args.variant == "release" and "release" in cmd_str:
                filtered.append(cmd)

            elif args.variant == "bundle" and "bundle" in cmd_str:
                filtered.append(cmd)

        if filtered:
            all_commands = filtered

    gradlew = None

    # Flutter builds retain their original execution path.
    if not needs_flutter and project_type != "flutter":

        agp_version = detect_agp_version(root)

        gradle_version = required_gradle_version(
            agp_version,
            toolchain.get("gradle_version")
        )

        print(f"Detected AGP version: {agp_version or 'unknown'}")
        print(f"Required Gradle version: {gradle_version or 'wrapper default'}")

        if gradle_version:
            gradlew = update_wrapper(
                root,
                gradle_version,
                log_dir
            )
        else:
            existing = root / "gradlew"

            if existing.exists():
                gradlew = existing

                try:
                    gradlew.chmod(
                        gradlew.stat().st_mode | 0o111
                    )
                except OSError:
                    pass

        if gradlew is None:
            print(
                "ERROR: Could not prepare Gradle Wrapper.",
                flush=True
            )
            return 1

    build_env: dict[str, str] = {}

    # Run preparation commands.
    for index, original_cmd in enumerate(prep_commands):

        cmd = list(original_cmd)

        if gradlew:
            cmd = normalize_gradle_command(cmd, gradlew)

        rc, _ = run(
            cmd,
            root,
            log_dir / f"prep-{index}-{int(time.time())}.log",
            build_env
        )

        if rc != 0:
            print(
                f"WARNING: Prep command failed: {' '.join(cmd)}",
                flush=True
            )

    # Run build commands.
    success = False
    last_rc = 1
    last_log = ""
    successful_command = None

    attempted_commands = []

    for index, original_cmd in enumerate(all_commands):

        cmd = list(original_cmd)

        if gradlew:
            cmd = normalize_gradle_command(cmd, gradlew)

        attempted_commands.append(cmd)

        rc, log = run(
            cmd,
            root,
            log_dir / f"build-{index}-{int(time.time())}.log",
            build_env
        )

        last_rc = rc
        last_log = log

        if rc == 0:
            success = True
            successful_command = cmd
            break

    result = {
        "project_root": str(root),
        "project_type": project_type,
        "agp_version": detect_agp_version(root),
        "gradle_wrapper": str(gradlew) if gradlew else None,
        "build_succeeded": success,
        "successful_command": successful_command,
        "exit_code": last_rc,
        "log_file": last_log,
        "prep_commands_run": prep_commands,
        "build_commands_attempted": attempted_commands,
    }

    output = json.dumps(result, indent=2)

    if args.output:
        Path(args.output).write_text(output, encoding="utf-8")
    else:
        print(output)

    gh_output = os.environ.get("GITHUB_OUTPUT")

    if gh_output:
        with open(gh_output, "a", encoding="utf-8") as f:

            f.write(
                f"build_succeeded={'true' if success else 'false'}\n"
            )

            f.write(f"exit_code={last_rc}\n")
            f.write(f"log_file={last_log}\n")

            if successful_command:
                f.write(
                    f"successful_command={' '.join(successful_command)}\n"
                )

            f.write("json<<EOF\n")
            f.write(json.dumps(result))
            f.write("\nEOF\n")

    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
