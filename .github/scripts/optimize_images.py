"""Shrink large images in public/images and convert JPG/PNG to WebP.

Runs automatically from .github/workflows/optimize-images.yml whenever images
are added (for example uploaded through the CMS), and can be run by hand:

    python .github/scripts/optimize_images.py            # optimize in place
    python .github/scripts/optimize_images.py --dry-run  # only report

What it does, for every image in public/images (and its subfolders):
  * JPG/JPEG/PNG larger than CONVERT_OVER_BYTES are resized so the long side
    is at most MAX_SIDE pixels, saved as .webp, and the original is deleted.
    Every reference to the old file name in the site's text files (content
    JSON, HTML, CSS, JS, CMS config) is rewritten to the new .webp name.
  * WebP files larger than REENCODE_WEBP_OVER_BYTES are resized/re-encoded in
    place (same name, so no references change).
  * Anything else (mp4, gif, svg, small files) is left alone.
A file is only replaced if the new version is actually smaller.
"""
import argparse
import os
import re
import sys
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[2]
IMAGES_DIR = ROOT / "public" / "images"

CONVERT_OVER_BYTES = 150 * 1024        # JPG/PNG above this become WebP
REENCODE_WEBP_OVER_BYTES = 300 * 1024  # WebP above this get re-encoded
TARGET_BYTES = 300 * 1024              # try to get each image under this
MAX_SIDE = 1600                        # px, long side
QUALITY_STEPS = (80, 70, 60)

CONVERT_EXTS = {".jpg", ".jpeg", ".png"}
# Text files that may mention image file names.
TEXT_EXTS = {".json", ".html", ".htm", ".css", ".js", ".yml", ".yaml", ".xml", ".md", ".txt"}
SKIP_DIRS = {".git", ".github", "node_modules", "public"}


def encode_webp(src: Path, dest: Path) -> int:
    """Write src as WebP to dest, shrinking until under TARGET_BYTES. Returns size."""
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)  # keep phone photos the right way up
        has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
        im = im.convert("RGBA" if has_alpha else "RGB")
        for side in (MAX_SIDE, 1200):
            frame = im.copy()
            frame.thumbnail((side, side), Image.LANCZOS)
            for quality in QUALITY_STEPS:
                frame.save(dest, "WEBP", quality=quality, method=6)
                if dest.stat().st_size <= TARGET_BYTES:
                    return dest.stat().st_size
    return dest.stat().st_size


def text_files():
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if Path(name).suffix.lower() in TEXT_EXTS:
                yield Path(dirpath) / name


def rewrite_references(renames: dict, dry_run: bool) -> dict:
    """Replace 'images/<old>' with 'images/<new>' in the site's text files."""
    if not renames:
        return {}
    pattern = re.compile(
        r"(?<=images/)(" + "|".join(re.escape(old) for old in sorted(renames, key=len, reverse=True)) + r")(?![\w.-])"
    )
    changed = {}
    for path in text_files():
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        new_text, n = pattern.subn(lambda m: renames[m.group(1)], text)
        if n:
            changed[str(path.relative_to(ROOT))] = n
            if not dry_run:
                path.write_text(new_text, encoding="utf-8")
    return changed


def unique_webp_name(src: Path) -> Path:
    dest = src.with_suffix(".webp")
    n = 1
    while dest.exists():
        dest = src.with_name(f"{src.stem}-{n}.webp")
        n += 1
    return dest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="report what would change without changing anything")
    args = parser.parse_args()

    renames = {}  # old path relative to public/images -> new path
    report = []
    saved = 0
    tmp = IMAGES_DIR / ".optimize-tmp.webp"

    for src in sorted(p for p in IMAGES_DIR.rglob("*") if p.is_file()):
        ext, size = src.suffix.lower(), src.stat().st_size
        convert = ext in CONVERT_EXTS and size > CONVERT_OVER_BYTES
        reencode = ext == ".webp" and size > REENCODE_WEBP_OVER_BYTES
        if not (convert or reencode):
            continue
        try:
            new_size = encode_webp(src, tmp)
        except Exception as exc:  # unreadable/corrupt file: leave it alone
            report.append(f"skipped {src.relative_to(IMAGES_DIR)} ({exc})")
            continue
        if new_size >= size:
            tmp.unlink()
            continue
        dest = unique_webp_name(src) if convert else src
        rel_old, rel_new = src.relative_to(IMAGES_DIR).as_posix(), dest.relative_to(IMAGES_DIR).as_posix()
        report.append(f"{rel_old} ({size // 1024} KB) -> {rel_new} ({new_size // 1024} KB)")
        saved += size - new_size
        if args.dry_run:
            tmp.unlink()
        else:
            tmp.replace(dest)
            if convert:
                src.unlink()
        if convert:
            renames[rel_old] = rel_new

    changed = rewrite_references(renames, args.dry_run)

    lines = ["## Image optimization" + (" (dry run)" if args.dry_run else "")]
    lines += [f"- {r}" for r in report] or ["- Nothing to optimize."]
    if report:
        lines.append(f"\nSaved {saved / 1024 / 1024:.1f} MB.")
    if changed:
        lines.append("\nUpdated references in: " + ", ".join(f"{f} ({n})" for f, n in sorted(changed.items())))
    out = "\n".join(lines)
    print(out)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(out + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
