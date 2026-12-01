"""Verify a downloaded delivery envelope without starting the API."""
import argparse
import json
from pathlib import Path
from delivery import verify_manifest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("--expected", help="Known SHA-256 from an independently kept receipt")
    args = parser.parse_args()
    try:
        envelope = json.loads(args.file.read_text(encoding="utf-8"))
        valid = verify_manifest(envelope)
        if args.expected is not None:
            valid = valid and args.expected == envelope["sha256"]
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        valid = False
    if not valid:
        parser.exit(1, "INVALID delivery or SHA-256 mismatch\n")
    print("OK", envelope["manifest"]["release"], envelope["sha256"])


if __name__ == "__main__":
    main()
