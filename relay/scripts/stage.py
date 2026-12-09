"""Copy contracts/ (schemas + vocab) and core/ into relay/_vendor/ before `vercel deploy`.

The Vercel project's root directory is relay/, so files outside it are not bundled.
Run from anywhere:  python3.11 relay/scripts/stage.py
"""

import os
import shutil

RELAY = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(RELAY)
VENDOR = os.path.join(RELAY, "_vendor")


def main():
    shutil.rmtree(VENDOR, ignore_errors=True)
    os.makedirs(os.path.join(VENDOR, "contracts"))
    shutil.copytree(os.path.join(REPO, "contracts", "schemas"), os.path.join(VENDOR, "contracts", "schemas"))
    shutil.copy2(os.path.join(REPO, "contracts", "vocab.yaml"), os.path.join(VENDOR, "contracts", "vocab.yaml"))
    core = os.path.join(REPO, "core")
    if os.path.isfile(os.path.join(core, "validate.py")):
        shutil.copytree(core, os.path.join(VENDOR, "core"),
                        ignore=shutil.ignore_patterns("tests", "__pycache__", "*.pyc"))
        print("staged contracts + core")
    else:
        print("staged contracts; core/validate.py not found, relay will use _core_stub.py")


if __name__ == "__main__":
    main()
