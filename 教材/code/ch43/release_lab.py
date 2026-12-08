"""Build the reviewed chapter 43 bundle, qualify it, then start it from verified bytes."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[3]
REVIEWED = "f6545591d12ae100e7980a67ff58007a6ff3c950"
ENTRY = Path("教材/code/ch43/access_lab.py")
LEDGER = Path("教材/code/ch29/runs/20261119T091508_955774Z/log.db")
WORKER = """import hashlib, runpy, sys
from pathlib import Path
entry = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(entry.parent))
runpy.run_path(str(entry), run_name="__main__")
module = Path(sys.modules["access"].__file__).resolve()
if module != entry.with_name("access.py"):
    raise SystemExit("unexpected resource module")
print("loaded access.py", hashlib.sha256(module.read_bytes()).hexdigest())
"""


def sha(content):
    return hashlib.sha256(content).hexdigest()


def launch(bundle, ledger, folder):
    # Archive produced by git, supplied only after build or release verification.
    with ZipFile(io.BytesIO(bundle)) as archive:
        expected = sha(archive.read(ENTRY.with_name("access.py").as_posix()))
        archive.extractall(folder)
    destination = folder / LEDGER
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(ledger)
    result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", WORKER,
                             str(folder / ENTRY)], check=True, stdout=subprocess.PIPE)
    lines = result.stdout.decode("utf8").splitlines()
    if lines[-1] != "loaded access.py " + expected:
        raise ValueError("running module digest")
    return lines


def deploy(bundle, ledger, record, signature, trusted, folder):
    trusted.verify(signature, record)
    release = json.loads(record)
    if release["revision"] != REVIEWED or release["entry"] != ENTRY.as_posix():
        raise ValueError("release policy")
    if sha(bundle) != release["sha256"]:
        raise ValueError("bundle digest")
    if sha(ledger) != release["ledger_sha256"]:
        raise ValueError("ledger digest")
    return launch(bundle, ledger, folder)


if __name__ == "__main__":
    bundle = subprocess.check_output(["git", "archive", "--format=zip", REVIEWED, "教材/code"],
                                     cwd=ROOT)
    signing_key = Ed25519PrivateKey.generate()
    trusted = signing_key.public_key()  # Supplied independently of the release record.
    ledger = (ROOT / LEDGER).read_bytes()  # Closed, frozen upstream teaching database.
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        tested = launch(bundle, ledger, root / "qualification")
        record = json.dumps(dict(revision=REVIEWED, entry=ENTRY.as_posix(),
                                 sha256=sha(bundle), ledger_sha256=sha(ledger)), sort_keys=True).encode()
        signature = signing_key.sign(record)
        observed = deploy(bundle, ledger, record, signature, trusted, root / "deployment")
        assert tested == observed
        print("revision", REVIEWED, "archive", sha(bundle))
        print(*observed[-5:], sep="\n")
        try:
            deploy(bundle + b"\n", ledger, record, signature, trusted, root / "refused")
        except ValueError as error:
            assert str(error) == "bundle digest" and not (root / "refused").exists()
            print("changed bundle refused before extraction")
        else:
            raise AssertionError("unexpected deployment")
        try:
            deploy(bundle, ledger + b"\n", record, signature, trusted, root / "wrong-input")
        except ValueError as error:
            assert str(error) == "ledger digest" and not (root / "wrong-input").exists()
            print("changed teaching input refused before extraction")
        else:
            raise AssertionError("unexpected input accepted")
