"""Check an rsTimes distribution bundle before upload or read it back from PyPI."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
import urllib.request


def _guard():
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")


def _read_file(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular release file: {path.name}")
    return path.read_bytes()


def _metadata(bundle, *, manifest_sha256=None):
    data = _read_file(bundle / "release-manifest.json")
    if manifest_sha256 is not None and hashlib.sha256(data).hexdigest() != manifest_sha256:
        raise ValueError("Uncertified release manifest")
    manifest = json.loads(data)
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?", manifest["version"]):
        raise ValueError("Invalid release version")
    if not manifest["wheels"] or len(manifest["sdists"]) != 1:
        raise ValueError("Expected wheels and one source distribution")
    expected = {}
    for group, suffix in (("wheels", ".whl"), ("sdists", ".tar.gz")):
        for row in manifest[group]:
            name = row["filename"]
            if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*", name)
                    or not name.endswith(suffix) or name in expected
                    or not re.fullmatch("[0-9a-f]{64}", row["sha256"])):
                raise ValueError(f"Invalid distribution entry: {name}")
            if type(row.get("size")) is not int or row["size"] < 0:
                raise ValueError(f"Invalid size: {name}")
            expected[name] = row
    sums = "".join(f"{row['sha256']}  dist/{name}\n" for name, row in expected.items())
    if _read_file(bundle / "SHA256SUMS") != sums.encode():
        raise ValueError("SHA256SUMS differs from release manifest")
    return manifest, expected


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Unexpected redirect during release verification")


def _open(opener, url):
    # Never forward headers or follow an unverified Location, even for one hop.
    if opener is urllib.request.urlopen:
        opener = urllib.request.build_opener(_NoRedirect()).open
    return opener(url, timeout=30)


def _remote(opener, version, expected, *, post):
    try:
        response = _open(opener, f"https://pypi.org/pypi/rsTimes/{version}/json")
    except HTTPError as error:
        if error.code != 404:
            raise
        return {}
    with response:
        urls = json.load(response)["urls"]
    if not isinstance(urls, list):
        raise ValueError("Expected a PyPI file list")
    present = {}
    for item in urls:
        name = item["filename"]
        if (name not in expected or name in present or item.get("yanked") is not False
                or item["digests"]["sha256"] != expected[name]["sha256"]):
            raise ValueError(f"Unexpected, yanked or conflicting PyPI file: {name}")
        if type(item.get("size")) is not int or item["size"] != expected[name]["size"]:
            raise ValueError(f"PyPI size mismatch: {name}")
        if post:
            if name.endswith(".tar.gz") or "url" in item:
                url = item["url"]
                parts = urlsplit(url)
                if (parts.scheme != "https" or parts.netloc != "files.pythonhosted.org"
                        or any(ord(char) <= 32 for char in url)):
                    raise ValueError("Untrusted distribution URL")
            if (item.get("packagetype") == "sdist") != name.endswith(".tar.gz"):
                raise ValueError(f"Unexpected PyPI package type: {name}")
        present[name] = item
    return present


def verify_pre(bundle_dir, *, opener=urllib.request.urlopen) -> dict:
    """Allow only missing files or an identical subset of the local release."""
    _guard()
    bundle = Path(bundle_dir)
    manifest, expected = _metadata(bundle)
    dist = bundle / "dist"
    if dist.is_symlink() or {path.name for path in dist.iterdir()} != expected.keys():
        raise ValueError("Local distribution set differs from release manifest")
    for name, row in expected.items():
        path = dist / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size != row["size"]:
            raise ValueError(f"Invalid local file: {name}")
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != row["sha256"]:
                raise ValueError(f"Local SHA-256 mismatch: {name}")
    present = _remote(opener, manifest["version"], expected, post=False)
    missing = sorted(expected.keys() - present.keys())
    return {"stage": "pre", "version": manifest["version"], "all_present": not missing,
            "present": sorted(present), "missing": missing}


def _source_bytes(opener, url, row):
    digest = hashlib.sha256()
    size = 0
    with _open(opener, url) as stream:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            if size > row["size"]:
                raise ValueError("Oversized source distribution")
            digest.update(chunk)
    if digest.hexdigest() != row["sha256"] or size != row["size"]:
        raise ValueError("Downloaded source distribution differs from manifest")
    return {"filename": row["filename"], "size": size, "sha256": digest.hexdigest()}


def verify_post(bundle_dir, *, opener=urllib.request.urlopen, sleep=time.sleep,
                max_attempts=10, retry_delay=15.0) -> dict:
    """Wait for the exact release set and verify the public source archive."""
    _guard()
    return _readback(bundle_dir, opener, sleep, max_attempts, retry_delay, download=True)


def _readback(bundle_dir, opener, sleep, max_attempts, retry_delay, *, download):
    if max_attempts < 1 or not math.isfinite(retry_delay) or retry_delay < 0:
        raise ValueError("Invalid retry limits")
    manifest, expected = _metadata(Path(bundle_dir))
    source, = manifest["sdists"]
    version = manifest["version"]
    failure = None
    for attempt in range(1, max_attempts + 1):
        try:
            present = _remote(opener, version, expected, post=True)
            if present.keys() == expected.keys():
                archive = None
                if download:
                    archive = _source_bytes(opener, present[source["filename"]]["url"], source)
                return {"stage": "post", "version": version, "files_verified": len(expected),
                        "sdist": archive, "attempts": attempt, "retries": attempt - 1}
            failure = ValueError(f"Missing PyPI files: {sorted(expected.keys() - present.keys())}")
        except HTTPError as error:
            if error.code != 404 and not 500 <= error.code < 600:
                raise
            failure = error
        except URLError as error:
            if not isinstance(error.reason, TimeoutError):
                raise
            failure = error
        except TimeoutError as error:
            failure = error
        if attempt < max_attempts:
            sleep(retry_delay)
    raise RuntimeError(f"PyPI readback failed after {max_attempts} attempts") from failure


def main():
    _guard()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True, choices=("pre", "post"))
    parser.add_argument("--bundle-dir", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--max-attempts", type=int, default=10)
    parser.add_argument("--retry-delay", type=float, default=15.0)
    parser.add_argument("--skip-sdist-download", action="store_true", help="Offline metadata tests only")
    args = parser.parse_args()
    if args.stage == "pre":
        result = verify_pre(args.bundle_dir)
    else:
        result = _readback(args.bundle_dir, urllib.request.urlopen, time.sleep, args.max_attempts,
                           args.retry_delay, download=not args.skip_sdist_download)
    encoded = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding="utf-8")
    else:
        print(encoded, end="")


if __name__ == "__main__":
    main()
