"""Frozen issue86 disposable graphs; real Git, explicitly synthetic Workers/API."""
from dataclasses import replace
import json
from pathlib import Path

from network_fixtures import git_bytes, gv
from personal_publication_fixtures import PublicationFixture


def old_files(root):
    files = {"product": b"old product\n", "work/deep/change": b"old nested\n",
             "stable-a": b"unchanged a\n", "stable-b": b"unchanged b\n",
             "fixed/a": b"unchanged c\n", "fixed/b": b"unchanged d\n",
             "fixed/nested/c": b"unchanged e\n"}
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)


def new_files(root):
    (root / "product").write_bytes(b"original ticket implemented\n")
    (root / "work/deep/change").write_bytes(b"new nested\n")


def snapshot(root, commit):
    """Independent native literal-tree oracle, not the production graph parser."""
    rows = git_bytes(root, "--no-replace-objects", "ls-tree", "-r", "-t", "-z", commit).split(b"\0")
    found = {commit: "commit", gv(root, "--no-replace-objects", "rev-parse", commit + "^{tree}"): "tree"}
    for row in rows:
        if row:
            mode, kind, sha = row.split(b"\t", 1)[0].split()
            key = sha.decode()
            assert key not in found or found[key] == kind.decode()
            found[key] = kind.decode()
    return found


def graph(root, remote, profile="b"):
    root.mkdir(); remote.mkdir()
    gv(root, "init", "--initial-branch=topic")
    gv(remote, "init", "--bare", "--initial-branch=topic")
    old_files(root)
    if profile == "shared":
        # Identical subtree under two paths; content-addressed sharing matters.
        # Native filesystem copy gives Git the same literal subtree OID.
        import shutil
        shutil.copytree(root / "fixed", root / "alias")
    gv(root, "add", "."); gv(root, "commit", "-m", "Known parent snapshot")
    parent = gv(root, "rev-parse", "HEAD")
    gv(remote, "fetch", "--no-tags", "--no-write-fetch-head", "--no-auto-maintenance", str(root), parent)
    gv(remote, "update-ref", "refs/heads/topic", parent)
    new_files(root)
    gv(root, "add", "."); gv(root, "commit", "-m", "Exact new snapshot")
    tip = gv(root, "rev-parse", "HEAD")
    return parent, tip


class GraphPublicationFixture(PublicationFixture):
    profile = "minimal"

    def setUp(self):
        super().setUp()
        if self.profile == "b":
            old_files(self.a)
            gv(self.a, "add", "."); gv(self.a, "commit", "-m", "Known parent snapshot")
            self.choices = replace(self.choices, paths=("product", "work"))

    def dispatch(self, request):
        result = super().dispatch(request)
        if self.profile == "b" and json.loads(request.prompt.split("\n", 1)[1])["purpose"] == "develop":
            new_files(Path(request.workspace))
        return result
