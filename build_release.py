"""Build a reproducible source release with an explicit, data-free file list."""

import argparse
from hashlib import sha256
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from install_local import PLUGIN_FILES


RELEASE_FILES = (*PLUGIN_FILES, "install_local.py", "build_release.py", ".gitignore",
                 "tests/test_library.py", "tests/test_pdf.py", "tests/test_qa.py",
                 "tests/test_release.py", "tests/test_comparison.py", "tests/test_library_search.py", "tests/test_local_pdf.py", "tests/smoke_hermes.py")


def build(source, output):
    source, output = Path(source), Path(output)
    payload = {}
    for name in sorted(RELEASE_FILES):
        path = source / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Missing or symlinked release file: {name}")
        payload[name] = path.read_bytes()
    version = re.search(r"^version: ([0-9]+\.[0-9]+\.[0-9]+)$", payload["plugin.yaml"].decode("utf-8"), re.MULTILINE)
    if version is None:
        raise ValueError("plugin.yaml must declare a semantic version.")
    manifest = "".join(f"{sha256(data).hexdigest()}  {name}\n" for name, data in payload.items())
    payload["MANIFEST.sha256"] = manifest.encode("utf-8")
    output.mkdir(parents=True, exist_ok=True)
    archive = output / f"research-library-{version[1]}.zip"
    with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=9) as release:
        for name, data in sorted(payload.items()):
            info = ZipInfo("research-library/" + name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            info.compress_type = ZIP_DEFLATED
            release.writestr(info, data)
    checksum = archive.with_suffix(".zip.sha256")
    checksum.write_text(f"{sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n", encoding="utf-8", newline="\n")
    return archive, checksum


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Directory for the release ZIP and checksum")
    args = parser.parse_args()
    for path in build(Path(__file__).resolve().parent, args.output.resolve()):
        print(path)


if __name__ == "__main__":
    main()
