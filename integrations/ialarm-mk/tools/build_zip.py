"""Build a reproducible installation archive from the checked-in component."""
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "ialarm-mk"
version = json.loads((COMPONENT / "manifest.json").read_text())["version"]
destination = ROOT / "dist" / f"ialarm-mk_{version}_LucaXTech.zip"
destination.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as z:
    files = sorted(p for p in COMPONENT.rglob("*") if p.is_file()
                   and "__pycache__" not in p.parts and p.suffix in {".py", ".json", ".md", ""}
                   and not p.name.startswith("."))
    for source in files:
        name = "ialarm-mk/" + source.relative_to(COMPONENT).as_posix()
        info = zipfile.ZipInfo(name, (2027, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o100644 << 16
        z.writestr(info, source.read_bytes())
    for name in ("README.md", "CHANGELOG.md", "LICENSE", "NOTICE.md"):
        info = zipfile.ZipInfo(name, (2027, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o100644 << 16
        z.writestr(info, (ROOT / name).read_bytes())
with zipfile.ZipFile(destination) as z:
    assert z.testzip() is None
print(destination)
