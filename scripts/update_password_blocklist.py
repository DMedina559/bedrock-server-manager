"""Refresh the offline list from a reviewed SecLists commit, or verify bundled bytes.

Run --check without network access. Updates require an explicit immutable revision;
review the diff and upstream license before committing. Passwords never leave BSM.
"""

import argparse
import hashlib
import json
import re
from pathlib import Path
from urllib.request import urlopen

DIRECTORY = Path(__file__).resolve().parents[1] / "src/bedrock_server_manager/data"
SOURCE = "Passwords/Common-Credentials/10k-most-common.txt"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", help="Reviewed 40-character upstream commit SHA")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        metadata = json.loads(
            (DIRECTORY / "common-passwords-source.json").read_text(encoding="utf-8")
        )
        blocklist_path = DIRECTORY / "common-passwords.txt"
        data = blocklist_path.read_bytes()
        with blocklist_path.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        if digest != metadata["sha256"]:
            raise SystemExit("Password blocklist SHA-256 mismatch.")
        entries = len(data.splitlines())
        if entries != metadata["entries"] or entries < 1000:
            raise SystemExit("Password blocklist entry count mismatch.")
        license_text = (DIRECTORY / "common-passwords.LICENSE").read_text(
            encoding="utf-8"
        )
        if "MIT License" not in license_text:
            raise SystemExit("Password blocklist license verification failed.")
        print("Offline password blocklist provenance verified.")
        return
    if not args.revision or not re.fullmatch(r"[a-f0-9]{40}", args.revision):
        parser.error("Use --check or supply a reviewed immutable --revision.")
    base = f"https://raw.githubusercontent.com/danielmiessler/SecLists/{args.revision}/"
    downloads = {}
    for local, remote in (
        ("common-passwords.txt", SOURCE),
        ("common-passwords.LICENSE", "LICENSE"),
    ):
        with urlopen(base + remote, timeout=30) as response:
            value = response.read(2_000_001)
        if len(value) > 2_000_000:
            raise ValueError("Unexpected upstream data size")
        value.decode("utf-8")
        downloads[local] = value
    data = downloads["common-passwords.txt"]
    if (
        len(data.splitlines()) < 1000
        or "MIT License" not in downloads["common-passwords.LICENSE"].decode()
    ):
        raise ValueError("Review changed upstream data/license before updating")
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    for name, value in downloads.items():
        (DIRECTORY / name).write_bytes(value)
    with (DIRECTORY / "common-passwords.txt").open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    (DIRECTORY / "common-passwords-source.json").write_text(
        json.dumps(
            {
                "repository": "https://github.com/danielmiessler/SecLists",
                "commit": args.revision,
                "path": SOURCE,
                "sha256": digest,
                "license": "MIT",
                "entries": len(data.splitlines()),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(
        "Updated offline password blocklist; review and commit the data and license together."
    )


if __name__ == "__main__":
    main()
