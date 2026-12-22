"""Build a new copy of a locally authorised 2.2.1 tree. Never edit the input."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys

BASE = Path(__file__).resolve().parent


def edit(root, filename, *edits):
    file = root / filename
    text = file.read_text(encoding="utf-8")
    for anchor, replacement in edits:
        if text.count(anchor) != 1:
            raise ValueError(f"Expected a unique 2.2.1 anchor in {filename}: {anchor!r}")
        text = text.replace(anchor, replacement)
    file.write_text(text, encoding="utf-8", newline="\n")


def integrate(out):
    for file in sorted((BASE / "additions").rglob("*")):
        if not file.is_file() or file.suffix not in {".py", ".css", ".js"}:
            continue
        dest = out / file.relative_to(BASE / "additions")
        if dest.exists():
            raise FileExistsError(dest)
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(file, dest)
    edit(out, "services/app.py",
         ("from .read_cache import ReadCache", """from .read_cache import ReadCache
from . import linkage_book
from .linkage_api import router as linkage_router"""),
         ("        app.state.changed = asyncio.Event()", """        app.state.changed = asyncio.Event()
        app.state.linkage_book = linkage_book.prepare() if ROLE in ("all", "data-service") else None"""),
         ("app.include_router(context_router)", "app.include_router(context_router)\napp.include_router(linkage_router)"))
    edit(out, "services/read_cache.py",
         ('ROUTES = frozenset((', 'ROUTES = frozenset(("/api/context/linkage", '))
    edit(out, "services/bootstrap.py",
         ("    prepare()\n    initialize()", """    prepare()
    from .linkage_index import prepare as index_news
    index_news()
    initialize()"""))
    edit(out, "web/app.js",
         ('const tabIcons = {', 'const tabIcons = {linkage:"network",'),
         ('  { key: "replay"', '''  { key: "linkage", short: "联动", name: "资产联动", en: "CROSS-ASSET CORRELATION" },
  { key: "replay"'''),
         ("      revision: 0,", '''      revision: 0,
      linkChoice: {a: "SPX.GI", b: "000300.SH", window: 20},'''),
         ('}).component("sourced-context"', '}).component("asset-linkage", AssetLinkage)\n.component("sourced-context"'))
    edit(out, "web/index.html",
         ('    <script defer src="/app.js"></script>', '''    <link rel="stylesheet" href="/linkage.css" />
    <script defer src="/asset-linkage.js"></script>
    <script defer src="/app.js"></script>'''),
         ('            <forecast-view v-if=', '''            <asset-linkage v-if="tab==='linkage'" :clock="s.decision_time" :assets="assets"
              v-model:choice="linkChoice" :pending="date!==day(s)"
              @set-date="setDate" @replay="go('replay')"></asset-linkage>
            <forecast-view v-if='''))
    edit(out, "web/tide.css", (":nth-child(6){margin-top:28px}", ":nth-child(7){margin-top:28px}"),
         ("nav button:nth-child(6):before", "nav button:nth-child(7):before"))


def build(source, out, runtime):
    source, out = source.resolve(), out.resolve()
    if out.exists() or out.is_relative_to(source):
        raise ValueError("Choose a new output directory outside Project")
    if not (source / "services/app.py").is_file():
        raise ValueError("Expected Project directory from 2.2.1")
    if any(source.rglob("*.sqlite-wal")):
        raise ValueError("Stop the application and checkpoint the archive first")
    ignore = shutil.ignore_patterns(".git", ".runtime", "__pycache__", "*.pyc", ".venv*",
                                    ".pytest_cache", ".coverage*", "发行包", "linkage.sqlite")
    shutil.copytree(source, out, ignore=ignore)
    integrate(out)
    if (out / "data/market.sqlite").is_file():
        subprocess.run([runtime, "-E", "-s", "-B", "-m", "services.linkage_index"], cwd=out, check=True)
    print(f"Ready: {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--runtime", default=sys.executable, help="Existing application Python 3.11")
    args = parser.parse_args()
    build(args.source, args.output, str(Path(args.runtime).resolve()))
